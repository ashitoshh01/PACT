import asyncio
from datetime import timedelta

import pytest

from app.connectors.google import docs_adapter
from app.connectors.google.oauth_client import WORKSPACE_SCOPES, encrypt_token
from app.core.security import create_access_token, hash_password
from app.enterprise.tools_registry import ProtectedToolExecutor
from app.models.common import utcnow
from app.models.oauth import OAuthConnection
from app.models.security import AuditLog, SecurityDecision
from app.models.task import Task
from app.models.user import User
from app.security.delegated_agent import (
    AgentAuthenticationError,
    authenticate_mcp_agent,
    authorize_delegated_operation,
    create_delegated_agent_client,
)
from app.security.intent_contract import build_frozen_intent_contract
from app.security.rbac import get_role_profile
from app.security.rebac import register_resource


def _make_user(db, *, email: str, role: str = "manager", environment: str = "protected") -> User:
    u = User(
        email=email,
        password_hash=hash_password("TestPass!2026"),
        display_name=email.split("@")[0],
        role=role,
        role_confirmed=True,
        auth_provider="local",
        environment=environment,
    )
    db.add(u)
    db.flush()
    return u


def _connect_google(db, user: User) -> OAuthConnection:
    conn = OAuthConnection(
        user_id=user.id,
        provider="google",
        provider_email=user.email,
        encrypted_access_token=encrypt_token("ya29.phase4-test-token"),
        encrypted_refresh_token=encrypt_token("1//phase4-refresh"),
        token_expires_at=utcnow() + timedelta(hours=1),
        granted_scopes=list(
            dict.fromkeys([*WORKSPACE_SCOPES, "https://www.googleapis.com/auth/documents"])
        ),
        status="CONNECTED",
    )
    db.add(conn)
    db.flush()
    return conn


def test_agent_client_lifecycle_and_secret_non_leakage(client):
    from app.core import database as db_mod

    with db_mod.SessionLocal() as db:
        mgr = _make_user(db, email="mgr.p4@company.com", role="manager")
        other = _make_user(db, email="other.p4@company.com", role="manager")
        db.commit()
        mgr_headers = {"Authorization": f"Bearer {create_access_token(mgr)}"}
        other_headers = {"Authorization": f"Bearer {create_access_token(other)}"}

    # Create delegated agent client
    resp = client.post(
        "/api/v1/agents",
        headers=mgr_headers,
        json={
            "name": "Cursor Local",
            "client_type": "cursor",
            "role_ceiling": "analyst",
            "allowed_providers": ["google"],
            "allowed_tools": ["docs.read_doc", "drive.list_files"],
            "default_max_sensitivity": "internal",
        },
    )
    assert resp.status_code == 201, resp.text
    created = resp.json()
    raw_key = created["api_key"]
    agent_id = created["agent"]["id"]
    assert raw_key.startswith("pact_mcp_")

    # List endpoint must never leak raw key or hash
    list_resp = client.get("/api/v1/agents", headers=mgr_headers)
    assert list_resp.status_code == 200
    assert raw_key not in list_resp.text
    assert "api_key_hash" not in list_resp.text

    # Other user cannot revoke manager's agent
    rev_other = client.post(f"/api/v1/agents/{agent_id}/revoke", headers=other_headers)
    assert rev_other.status_code == 403

    # Owner revokes agent -> immediate authentication failure
    rev_ok = client.post(f"/api/v1/agents/{agent_id}/revoke", headers=mgr_headers)
    assert rev_ok.status_code == 200
    assert rev_ok.json()["agent"]["is_active"] is False

    with db_mod.SessionLocal() as db:
        with pytest.raises(AgentAuthenticationError, match="revoked"):
            authenticate_mcp_agent(db, raw_api_key=raw_key)


def test_role_ceiling_escalation_blocked(client):
    from app.core import database as db_mod

    with db_mod.SessionLocal() as db:
        intern = _make_user(db, email="intern.p4@company.com", role="intern")
        db.commit()
        intern_headers = {"Authorization": f"Bearer {create_access_token(intern)}"}

    # Intern cannot create an agent with role_ceiling='manager'
    resp1 = client.post(
        "/api/v1/agents",
        headers=intern_headers,
        json={"name": "Escalated", "role_ceiling": "manager"},
    )
    assert resp1.status_code == 403

    # Intern cannot create an agent with default_max_sensitivity='confidential'
    resp2 = client.post(
        "/api/v1/agents",
        headers=intern_headers,
        json={"name": "EscalatedSens", "role_ceiling": "intern", "default_max_sensitivity": "confidential"},
    )
    assert resp2.status_code == 403


def test_delegated_agent_authorized_execution_and_ceiling_enforcement(db_session, monkeypatch):
    mgr = _make_user(db_session, email="exec.p4@company.com", role="manager")
    _connect_google(db_session, mgr)
    register_resource(
        db_session,
        owner_user_id=mgr.id,
        external_id="gdoc_p4_1",
        resource_type="google_doc",
        title="Delegated Doc",
        sensitivity="internal",
    )

    _, raw_key = create_delegated_agent_client(
        db_session,
        bound_user=mgr,
        name="Claude Desktop",
        client_type="claude_desktop",
        role_ceiling="analyst",
        allowed_providers=["google"],
        allowed_tools=["docs.read_doc"],
        default_max_sensitivity="internal",
    )
    agent = authenticate_mcp_agent(db_session, raw_api_key=raw_key)

    # 1. Allowed tool within ceiling -> ALLOW + ProtectedToolExecutor succeeds
    task, action, dec, tok, eval_res = authorize_delegated_operation(
        db_session,
        agent=agent,
        tool_name="docs.read_doc",
        operation="read",
        arguments={"document_id": "gdoc_p4_1"},
    )
    assert dec.decision == "ALLOW", eval_res.explanation
    assert tok is not None
    assert tok.principal_id == mgr.id

    async def _fake_read(access_token: str, *, document_id: str):
        return {"document_id": document_id, "title": "Delegated Doc", "content": "Phase 4 OK"}

    monkeypatch.setattr(docs_adapter, "read_doc_async", _fake_read)
    out = asyncio.run(
        ProtectedToolExecutor.execute_async(
            db_session,
            token=tok,
            action_id=action.id,
            tool_name="docs.read_doc",
            resource_id="gdoc_p4_1",
            arguments={"document_id": "gdoc_p4_1"},
            user_id=mgr.id,
            environment="protected",
            task_id=task.id,
        )
    )
    assert out["content"] == "Phase 4 OK"

    # 2. Tool outside agent's allowed_tools (even though manager has it) -> DENY
    _, _, dec_denied, tok_denied, eval_denied = authorize_delegated_operation(
        db_session,
        agent=agent,
        tool_name="gmail.send_message",
        operation="write",
        arguments={"to": "exec.p4@company.com", "subject": "Hi", "body": "Test"},
    )
    assert dec_denied.decision == "DENY"
    assert tok_denied is None
    assert "DELEGATED_AGENT_TOOL_DENIED" in eval_denied.reason_codes

    audits = db_session.query(AuditLog).filter(AuditLog.actor == f"mcp:{agent.client.id}").all()
    assert len(audits) >= 2


def test_delegated_agent_cannot_use_other_users_or_contained_task(db_session):
    alice = _make_user(db_session, email="alice.p4@company.com", role="manager")
    bob = _make_user(db_session, email="bob.p4@company.com", role="manager")
    _connect_google(db_session, alice)

    _, alice_key = create_delegated_agent_client(
        db_session,
        bound_user=alice,
        name="Alice Agent",
        role_ceiling="manager",
        allowed_providers=["google"],
        allowed_tools=["drive.list_files"],
    )
    agent = authenticate_mcp_agent(db_session, raw_api_key=alice_key)

    # Bob's task cannot be used by Alice's delegated agent
    bobs_task = Task(
        user_id=bob.id,
        title="Bob Task",
        description="List files",
        scenario_type="auto",
        run_mode="protected",
        priority="normal",
        status="RUNNING",
        environment="protected",
    )
    db_session.add(bobs_task)
    db_session.flush()
    bobs_task.intent_contract_json = build_frozen_intent_contract(
        task_id=bobs_task.id,
        prompt="List files",
        user=bob,
        role_profile=get_role_profile(db_session, bob.role),
        accessible_resources=[],
    )

    with pytest.raises(PermissionError, match="does not belong to bound user"):
        authorize_delegated_operation(
            db_session,
            agent=agent,
            tool_name="drive.list_files",
            operation="read",
            arguments={"page_size": 10},
            pact_task_id=bobs_task.id,
        )

    # Contained task belonging to Alice must also be rejected
    contained_task = Task(
        user_id=alice.id,
        title="Contained Task",
        description="List files",
        scenario_type="auto",
        run_mode="protected",
        priority="normal",
        status="RUNNING",
        environment="protected",
        is_contained=True,
    )
    db_session.add(contained_task)
    db_session.flush()
    contained_task.intent_contract_json = build_frozen_intent_contract(
        task_id=contained_task.id,
        prompt="List files",
        user=alice,
        role_profile=get_role_profile(db_session, alice.role),
        accessible_resources=[],
    )

    with pytest.raises(PermissionError, match="contained or closed"):
        authorize_delegated_operation(
            db_session,
            agent=agent,
            tool_name="drive.list_files",
            operation="read",
            arguments={"page_size": 10},
            pact_task_id=contained_task.id,
        )


def test_unprotected_environment_user_rejected_for_delegated_agent(db_session):
    normal_user = _make_user(db_session, email="normal.p4@company.com", role="manager", environment="normal")
    _, key = create_delegated_agent_client(
        db_session,
        bound_user=normal_user,
        name="Normal Agent",
        role_ceiling="analyst",
        allowed_providers=["google"],
    )
    with pytest.raises(AgentAuthenticationError, match="protected environment"):
        authenticate_mcp_agent(db_session, raw_api_key=key)
