import asyncio
from datetime import timedelta
import urllib.parse

import pytest

from app.connectors.google.oauth_client import (
    decrypt_token,
    get_valid_google_access_token_sync,
    redact_secrets,
    sign_oauth_state,
    upsert_oauth_connection,
    verify_oauth_state,
)
from app.core import database as db_mod
from app.core.config import Settings, get_settings
from app.core.security import create_access_token, hash_password
from app.models.automation import Automation, AutomationRun
from app.models.common import utcnow
from app.models.security import AuditLog
from app.models.task import Task
from app.models.user import User
from app.services.automation_service import execute_automation, recover_stale_automation_runs


def _create_user(db, *, email: str, role: str = "manager") -> User:
    u = User(
        email=email,
        password_hash=hash_password("TestPass!2026"),
        display_name=email.split("@")[0],
        role=role,
        role_confirmed=True,
        auth_provider="local",
        environment="protected",
    )
    db.add(u)
    db.flush()
    return u


def test_oauth_state_single_use_and_replay_rejected(db_session):
    state_db = sign_oauth_state({"flow": "login", "role": "developer"})
    data = verify_oauth_state(state_db, db=db_session, expected_flow="login")
    assert data["flow"] == "login"

    # Replaying the same state against DB is rejected
    with pytest.raises(ValueError, match="already been used"):
        verify_oauth_state(state_db, db=db_session, expected_flow="login")

    # Cross-flow state is rejected
    state_conn = sign_oauth_state({"flow": "connect_workspace", "user_id": "usr_1"})
    with pytest.raises(ValueError, match="flow"):
        verify_oauth_state(state_conn, db=db_session, expected_flow="login")

    # In-memory fallback (db=None) also rejects replay
    state_mem = sign_oauth_state({"flow": "login"})
    verify_oauth_state(state_mem, expected_flow="login")
    with pytest.raises(ValueError, match="already been used"):
        verify_oauth_state(state_mem, expected_flow="login")


def test_production_requires_dedicated_keys():
    bad_prod = Settings(
        APP_ENV="production",
        SECRET_KEY="a" * 40,
        OAUTH_ENCRYPTION_KEY="",
    )
    with pytest.raises(RuntimeError, match="OAUTH_ENCRYPTION_KEY"):
        bad_prod.validate_production_security()

    bad_default_secret = Settings(
        APP_ENV="production",
        SECRET_KEY="local-pact-development-secret-key-at-least-32-chars",
        OAUTH_ENCRYPTION_KEY="b" * 40,
    )
    with pytest.raises(RuntimeError, match="SECRET_KEY"):
        bad_default_secret.validate_production_security()

    good_prod = Settings(
        APP_ENV="production",
        SECRET_KEY="x" * 40,
        OAUTH_ENCRYPTION_KEY="y" * 40,
    )
    good_prod.validate_production_security()


def test_refresh_token_rotation_and_secret_redaction(db_session, monkeypatch):
    user = _create_user(db_session, email="rot@company.com")
    conn = upsert_oauth_connection(
        db_session,
        user_id=user.id,
        provider_email="rot@gmail.com",
        access_token="ya29.old_access",
        refresh_token="1//old_refresh",
        expires_in=-10,  # already expired
        scopes=["https://www.googleapis.com/auth/drive.readonly"],
    )
    db_session.commit()

    class _MockResp:
        status_code = 200

        def json(self):
            return {
                "access_token": "ya29.new_access_token",
                "refresh_token": "1//rotated_refresh_token",
                "expires_in": 3600,
            }

    class _MockClient:
        def __init__(self, *args, **kwargs):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def post(self, *args, **kwargs):
            return _MockResp()

    from app.connectors.google import oauth_client

    monkeypatch.setattr(oauth_client.httpx, "Client", _MockClient)
    new_tok, updated_conn = get_valid_google_access_token_sync(db_session, user_id=user.id)
    assert new_tok == "ya29.new_access_token"
    assert decrypt_token(updated_conn.encrypted_refresh_token) == "1//rotated_refresh_token"

    redacted = redact_secrets("Error with Bearer ya29.secret_123 and 1//refresh_456")
    assert "ya29.secret_123" not in redacted
    assert "1//refresh_456" not in redacted


def test_connector_callback_validates_session_and_rejects_replay(client, monkeypatch):
    with db_mod.SessionLocal() as db:
        alice = _create_user(db, email="alice.cb@company.com")
        bob = _create_user(db, email="bob.cb@company.com")
        db.commit()
        alice_id = alice.id
        bob_tok = create_access_token(bob)

    from app.api import connectors as conn_api

    async def mock_exchange(*, code, redirect_uri):
        return {
            "access_token": "ya29.cb_tok",
            "refresh_token": "1//cb_ref",
            "expires_in": 3600,
            "scope": "https://www.googleapis.com/auth/drive.readonly",
        }

    async def mock_userinfo(access_token):
        return {"email": "alice.cb@gmail.com", "email_verified": True}

    monkeypatch.setattr(conn_api, "exchange_code_for_tokens", mock_exchange)
    monkeypatch.setattr(conn_api, "fetch_google_userinfo", mock_userinfo)

    state = sign_oauth_state({"flow": "connect_workspace", "user_id": alice_id})

    # 1. Cross-user session cookie mismatch is rejected
    mismatch_resp = client.get(
        f"/api/v1/connectors/google/callback?code=c1&state={urllib.parse.quote(state)}",
        headers={"Authorization": f"Bearer {bob_tok}"},
        follow_redirects=False,
    )
    assert mismatch_resp.status_code == 302
    assert "error=" in mismatch_resp.headers["location"]

    # 2. Replay of the same state is rejected
    replay_resp = client.get(
        f"/api/v1/connectors/google/callback?code=c1&state={urllib.parse.quote(state)}",
        follow_redirects=False,
    )
    assert replay_resp.status_code == 302
    assert "error=" in replay_resp.headers["location"]


def test_automation_idempotency_claims_permission_recheck_and_crash_recovery(db_session):
    user = _create_user(db_session, email="auto.rel@company.com")
    auto = Automation(
        owner_user_id=user.id,
        name="Weekly Summary",
        description="Summarize status",
        prompt_template="Summarize our weekly status: security, reliability.",
        trigger_type="cron",
        cron_expression="0 9 * * 1",
        enabled=True,
        required_connectors=[],
    )
    db_session.add(auto)
    db_session.commit()

    # 1. Idempotency key prevents duplicate runs
    r1 = asyncio.run(
        execute_automation(
            db_session,
            automation=auto,
            user=user,
            triggered_by="cron",
            run_sync=True,
            idempotency_key="cron:auto:slot1",
            slot_key="slot1",
        )
    )
    r2 = asyncio.run(
        execute_automation(
            db_session,
            automation=auto,
            user=user,
            triggered_by="cron",
            run_sync=True,
            idempotency_key="cron:auto:slot1",
            slot_key="slot1",
        )
    )
    assert r1.id == r2.id
    assert r1.task_id == r2.task_id

    # 2. Second distinct run generates a fresh TaskIntentContract
    r3 = asyncio.run(
        execute_automation(
            db_session,
            automation=auto,
            user=user,
            triggered_by="manual",
            run_sync=True,
            idempotency_key="manual:slot2",
        )
    )
    assert r3.task_id != r1.task_id
    t1 = db_session.get(Task, r1.task_id)
    t3 = db_session.get(Task, r3.task_id)
    assert t1 is not None and t3 is not None
    assert t1.intent_contract_json["contract_hash"] != t3.intent_contract_json["contract_hash"]

    # 3. Active lock blocks concurrent worker claim
    auto.locked_until = utcnow() + timedelta(minutes=5)
    db_session.commit()
    with pytest.raises(RuntimeError, match="already claimed"):
        asyncio.run(execute_automation(db_session, automation=auto, user=user, triggered_by="cron", run_sync=True))

    # 4. Stale lock + RUNNING run is recovered safely
    auto.locked_until = utcnow() - timedelta(minutes=1)
    stale_run = AutomationRun(
        automation_id=auto.id,
        task_id=r1.task_id,
        triggered_by="cron",
        status="RUNNING",
    )
    db_session.add(stale_run)
    db_session.commit()

    recovered_count = recover_stale_automation_runs(db_session)
    assert recovered_count == 1
    db_session.refresh(stale_run)
    db_session.refresh(auto)
    assert stale_run.status == "FAILED"
    assert auto.locked_until is None

    # 5. Permission recheck blocks when required Google connector is not connected
    auto.required_connectors = ["google"]
    auto.steps_template = [{"step_id": "s1", "tool": "gmail.search_messages", "arguments": {"query": "in:inbox"}}]
    db_session.commit()
    with pytest.raises(PermissionError, match="Google Workspace"):
        asyncio.run(execute_automation(db_session, automation=auto, user=user, triggered_by="manual", run_sync=True))
    denied_audit = (
        db_session.query(AuditLog)
        .filter(AuditLog.event_type == "AUTOMATION_PERMISSION_DENIED", AuditLog.resource_id == auto.id)
        .first()
    )
    assert denied_audit is not None
