import asyncio
from datetime import timedelta

import pytest

from app.connectors.google import docs_adapter, drive_adapter
from app.connectors.google._http import google_api_request_async
from app.connectors.google.oauth_client import WORKSPACE_SCOPES, encrypt_token
from app.core.security import create_access_token, hash_password
from app.enterprise.tools_registry import (
    TOOL_CATALOG,
    DriveGetFileMetadataArgs,
    ProtectedToolExecutor,
    ToolDefinition,
)
from app.models.common import utcnow
from app.models.knowledge import KBDocument, KnowledgeBase
from app.models.oauth import OAuthConnection
from app.models.rebac import RebacTuple
from app.models.security import AuditLog, SecurityDecision
from app.models.task import AgentAction, Task
from app.models.user import User
from app.rag import ingestion_service
from app.security.contracts import (
    ActionRequest,
    AuthorizedExecutionToken,
    SecurityBypassError,
    canonical_arguments_hash,
    gateway_execution_context,
    is_gateway_execution_active,
)
from app.security.gateway import PactGateway
from app.security.intent_contract import build_frozen_intent_contract
from app.security.rbac import get_role_profile
from app.security.rebac import ensure_rebac_tuple, register_resource


def _make_user(db, *, email: str, role: str = "manager") -> User:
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


def _connect_google(db, user: User) -> OAuthConnection:
    conn = OAuthConnection(
        user_id=user.id,
        provider="google",
        provider_email=user.email,
        encrypted_access_token=encrypt_token("ya29.test-access-token"),
        encrypted_refresh_token=encrypt_token("1//test-refresh-token"),
        token_expires_at=utcnow() + timedelta(hours=1),
        granted_scopes=list(
            dict.fromkeys([*WORKSPACE_SCOPES, "https://www.googleapis.com/auth/documents"])
        ),
        status="CONNECTED",
    )
    db.add(conn)
    db.flush()
    return conn


def _auth_headers(user: User) -> dict[str, str]:
    tok = create_access_token(user)
    return {"Authorization": f"Bearer {tok}"}


# ---------------------------------------------------------------------------
# 1. Direct adapter & gateway_execution_context bypass attempts
# ---------------------------------------------------------------------------


def test_gateway_execution_context_cannot_be_activated_without_valid_token(db_session):
    with pytest.raises(SecurityBypassError):
        with gateway_execution_context():
            pass

    forged = AuthorizedExecutionToken(
        action_id="act_forged",
        decision_id="dec_forged",
        tool_name="drive.list_files",
        resource_id="DRIVE_ROOT",
        arguments_hash=canonical_arguments_hash({"page_size": 10}),
        policy_version="v2.0",
        environment="protected",
        expires_at=9999999999,
        signature="0" * 64,
        principal_id="usr_forged",
        task_id="tsk_forged",
        token_id="tok_forged",
    )
    with pytest.raises(SecurityBypassError):
        with gateway_execution_context(
            forged,
            action_id="act_forged",
            tool_name="drive.list_files",
            resource_id="DRIVE_ROOT",
            arguments_hash=canonical_arguments_hash({"page_size": 10}),
            principal_id="usr_forged",
            task_id="tsk_forged",
        ):
            pass

    assert is_gateway_execution_active() is False


def test_direct_google_adapter_call_blocked_without_gateway():
    with pytest.raises(SecurityBypassError):
        asyncio.run(
            google_api_request_async(
                "GET",
                "https://www.googleapis.com/drive/v3/files",
                access_token="fake-token",
            )
        )


# ---------------------------------------------------------------------------
# 2. Authorized and unauthorized connector sync (/connectors/google/sync)
# ---------------------------------------------------------------------------


def test_connector_sync_authorized_goes_through_gateway_and_audits(client, monkeypatch):
    from app.core import database as db_mod

    with db_mod.SessionLocal() as db:
        user = _make_user(db, email="sync.ok@company.com", role="manager")
        _connect_google(db, user)
        db.commit()
        user_id = user.id
        headers = _auth_headers(user)

    async def _fake_list_files(access_token: str, *, page_size: int = 25, mime_type=None):
        assert is_gateway_execution_active() is True
        return {
            "files": [
                {
                    "file_id": "gdoc_sync_1",
                    "title": "Q4 Security Plan",
                    "resource_type": "google_doc",
                    "mime_type": "application/vnd.google-apps.document",
                    "web_view_link": "https://docs.google.com/document/d/gdoc_sync_1",
                }
            ]
        }

    monkeypatch.setattr(drive_adapter, "list_files_async", _fake_list_files)

    resp = client.post("/api/v1/connectors/google/sync", headers=headers)
    assert resp.status_code == 200, resp.text
    data = resp.json()
    assert data["synced_count"] == 1
    assert data["resources"][0]["external_id"] == "gdoc_sync_1"

    with db_mod.SessionLocal() as db:
        decisions = db.query(SecurityDecision).filter(SecurityDecision.user_id == user_id).all()
        audits = db.query(AuditLog).filter(AuditLog.user_id == user_id, AuditLog.event_type == "SECURITY_DECISION").all()
        assert len(decisions) >= 1
        assert decisions[-1].decision == "ALLOW"
        assert len(audits) >= 1
        assert audits[-1].actor == "system:connector_sync"


def test_connector_sync_unauthorized_denied_by_gateway(client, monkeypatch):
    from app.core import database as db_mod

    with db_mod.SessionLocal() as db:
        # User has no Google OAuth connection -> PactGateway must DENY
        user = _make_user(db, email="sync.nooauth@company.com", role="manager")
        db.commit()
        user_id = user.id
        headers = _auth_headers(user)

    called = False

    async def _should_not_run(*args, **kwargs):
        nonlocal called
        called = True
        return {"files": []}

    monkeypatch.setattr(drive_adapter, "list_files_async", _should_not_run)

    resp = client.post("/api/v1/connectors/google/sync", headers=headers)
    assert resp.status_code == 403
    assert called is False

    with db_mod.SessionLocal() as db:
        decisions = db.query(SecurityDecision).filter(SecurityDecision.user_id == user_id).all()
        assert len(decisions) >= 1
        assert decisions[-1].decision == "DENY"


# ---------------------------------------------------------------------------
# 3. Synchronous & asynchronous KB Google ingestion
# ---------------------------------------------------------------------------


def test_kb_google_sync_and_async_ingestion_via_gateway(client, monkeypatch):
    from app.core import database as db_mod

    with db_mod.SessionLocal() as db:
        user = _make_user(db, email="kbsync@company.com", role="manager")
        _connect_google(db, user)
        kb = KnowledgeBase(
            owner_user_id=user.id,
            name="Gateway KB",
            description="Test KB",
            default_sensitivity="internal",
        )
        db.add(kb)
        db.flush()
        register_resource(
            db,
            owner_user_id=user.id,
            external_id=kb.id,
            resource_type="knowledge_base",
            title=kb.name,
            sensitivity="internal",
        )
        db.commit()
        kb_id = kb.id
        user_id = user.id
        headers = _auth_headers(user)

    async def _fake_read_doc_async(access_token: str, *, document_id: str):
        assert is_gateway_execution_active() is True
        return {
            "document_id": document_id,
            "title": f"Doc {document_id}",
            "content": "PACT V4 universal gateway enforces zero trust across all ingestion paths.",
        }

    monkeypatch.setattr(docs_adapter, "read_doc_async", _fake_read_doc_async)

    # A. Synchronous KB Google ingestion
    resp_sync = client.post(
        f"/api/v1/knowledge/bases/{kb_id}/sync-google",
        headers=headers,
        json={
            "items": [{"source_type": "google_doc", "external_id": "gdoc_kb_sync_1", "title": "Sync Doc"}],
            "run_sync": True,
        },
    )
    assert resp_sync.status_code == 200, resp_sync.text
    docs_sync = resp_sync.json()
    assert len(docs_sync) == 1
    assert docs_sync[0]["indexing_status"] == "completed"

    # B. Asynchronous KB Google ingestion (verify no raw access_token is passed)
    captured_schedule_args = []

    def _fake_schedule(document_id: str):
        captured_schedule_args.append(document_id)

    monkeypatch.setattr("app.api.knowledge.schedule_document_indexing", _fake_schedule)

    resp_async = client.post(
        f"/api/v1/knowledge/bases/{kb_id}/sync-google",
        headers=headers,
        json={
            "items": [{"source_type": "google_doc", "external_id": "gdoc_kb_async_1", "title": "Async Doc"}],
            "run_sync": False,
        },
    )
    assert resp_async.status_code == 200, resp_async.text
    async_doc_id = resp_async.json()[0]["id"]
    assert captured_schedule_args == [async_doc_id]

    # Run background runner directly and verify it fetches via PactGateway
    asyncio.run(ingestion_service._background_index_runner(async_doc_id))

    with db_mod.SessionLocal() as db:
        doc_row = db.get(KBDocument, async_doc_id)
        assert doc_row is not None
        assert doc_row.indexing_status == "completed"
        decisions = db.query(SecurityDecision).filter(SecurityDecision.user_id == user_id).all()
        assert len(decisions) >= 2
        assert all(d.decision == "ALLOW" for d in decisions[-2:])


# ---------------------------------------------------------------------------
# 4. Token replay, argument tampering, and TOCTOU revocation
# ---------------------------------------------------------------------------


def test_token_replay_and_argument_tampering_blocked(db_session):
    user = _make_user(db_session, email="replay.tamper@company.com", role="manager")
    args = {"records": "item1\nitem2", "title": "Safe Summary"}
    task = Task(
        user_id=user.id,
        title="Replay Test",
        description="Summarize records",
        scenario_type="auto",
        run_mode="protected",
        priority="normal",
        status="RUNNING",
        environment="protected",
    )
    db_session.add(task)
    db_session.flush()
    action = AgentAction(
        task_id=task.id,
        tool_name="transform.summarize_records",
        operation="compute",
        resource_type="local_compute",
        resource_id="local_compute",
        arguments_summary="test",
        arguments_json=args,
        execution_status="PROPOSED",
    )
    db_session.add(action)
    db_session.flush()

    contract = build_frozen_intent_contract(
        task_id=task.id,
        prompt="Summarize records",
        user=user,
        role_profile=get_role_profile(db_session, user.role),
        accessible_resources=[],
    )
    req = ActionRequest(
        action_id=action.id,
        task_id=task.id,
        step_id=None,
        agent_id="pact-agent",
        principal_id=user.id,
        principal_role=user.role,
        environment="protected",
        tool_name="transform.summarize_records",
        operation="compute",
        arguments=args,
        intent_contract=contract,
        skip_oauth_check=True,
    )
    _, token, _ = PactGateway.authorize(db_session, user=user, task=task, request=req)
    assert token is not None

    # Tampered arguments must fail
    with pytest.raises(SecurityBypassError):
        ProtectedToolExecutor.execute(
            db_session,
            token=token,
            action_id=action.id,
            tool_name="transform.summarize_records",
            resource_id="local_compute",
            arguments={"records": "TAMPERED", "title": "Safe Summary"},
            user_id=user.id,
            environment="protected",
            task_id=task.id,
        )

    # First legitimate execution succeeds
    res = ProtectedToolExecutor.execute(
        db_session,
        token=token,
        action_id=action.id,
        tool_name="transform.summarize_records",
        resource_id="local_compute",
        arguments=args,
        user_id=user.id,
        environment="protected",
        task_id=task.id,
    )
    assert "summary" in res

    # Replay of same token must fail
    with pytest.raises(SecurityBypassError):
        ProtectedToolExecutor.execute(
            db_session,
            token=token,
            action_id=action.id,
            tool_name="transform.summarize_records",
            resource_id="local_compute",
            arguments=args,
            user_id=user.id,
            environment="protected",
            task_id=task.id,
        )


def test_toctou_rebac_revocation_and_generic_rebac_managed_tool(db_session):
    owner = _make_user(db_session, email="owner.toctou@company.com", role="manager")
    reader = _make_user(db_session, email="reader.toctou@company.com", role="manager")
    _connect_google(db_session, owner)
    _connect_google(db_session, reader)

    reg = register_resource(
        db_session,
        owner_user_id=owner.id,
        external_id="gdoc_toctou_1",
        resource_type="google_doc",
        title="TOCTOU Doc",
        sensitivity="internal",
    )
    # Grant reader viewer access initially
    tup = ensure_rebac_tuple(
        db_session,
        object_type="google_doc",
        object_id="gdoc_toctou_1",
        relation="viewer",
        subject_type="user",
        subject_id=reader.id,
        granted_by_user_id=owner.id,
    )
    db_session.flush()

    args = {"document_id": "gdoc_toctou_1"}
    task = Task(
        user_id=reader.id,
        title="TOCTOU Read",
        description="Read gdoc_toctou_1",
        scenario_type="auto",
        run_mode="protected",
        priority="normal",
        status="RUNNING",
        environment="protected",
    )
    db_session.add(task)
    db_session.flush()
    action = AgentAction(
        task_id=task.id,
        tool_name="docs.read_doc",
        operation="read",
        resource_type="google_doc",
        resource_id="gdoc_toctou_1",
        arguments_summary="gdoc_toctou_1",
        arguments_json=args,
        execution_status="PROPOSED",
    )
    db_session.add(action)
    db_session.flush()

    contract = build_frozen_intent_contract(
        task_id=task.id,
        prompt="Read gdoc_toctou_1",
        user=reader,
        role_profile=get_role_profile(db_session, reader.role),
        accessible_resources=[
            {
                "external_id": reg.external_id,
                "title": reg.title,
                "resource_type": reg.resource_type,
                "blocked_by_rbac_ceiling": False,
            }
        ],
    )
    req = ActionRequest(
        action_id=action.id,
        task_id=task.id,
        step_id=None,
        agent_id="pact-agent",
        principal_id=reader.id,
        principal_role=reader.role,
        environment="protected",
        tool_name="docs.read_doc",
        operation="read",
        arguments=args,
        intent_contract=contract,
    )
    dec, token, _ = PactGateway.authorize(db_session, user=reader, task=task, request=req)
    assert dec.decision == "ALLOW", dec.explanation
    assert token is not None

    # Revoke ReBAC access AFTER authorization and BEFORE execution
    db_session.delete(tup)
    db_session.flush()

    with pytest.raises(SecurityBypassError, match="TOCTOU ReBAC revalidation failed"):
        ProtectedToolExecutor.execute(
            db_session,
            token=token,
            action_id=action.id,
            tool_name="docs.read_doc",
            resource_id="gdoc_toctou_1",
            arguments=args,
            user_id=reader.id,
            environment="protected",
            task_id=task.id,
        )

    # Verify generic rebac_managed=True works for non-Google resource types
    TOOL_CATALOG["_test.custom_rebac"] = ToolDefinition(
        name="_test.custom_rebac",
        connector_name="custom",
        description="Test custom rebac tool",
        args_schema=DriveGetFileMetadataArgs,
        operation="read",
        resource_type="custom_repo",
        base_sensitivity="internal",
        is_write=False,
        is_sensitive_capability=False,
        requires_approval_by_default=False,
        required_scopes=(),
        rebac_managed=True,
        sync_adapter=lambda _tok, a: {"ok": a.file_id},
    )
    try:
        tok2 = AuthorizedExecutionToken.mint(
            action_id=action.id,
            decision_id=dec.id,
            tool_name="_test.custom_rebac",
            resource_id="repo_secret_1",
            arguments_hash=canonical_arguments_hash({"file_id": "repo_secret_1"}),
            principal_id=reader.id,
            task_id=task.id,
        )
        with pytest.raises(SecurityBypassError, match="TOCTOU ReBAC revalidation failed"):
            ProtectedToolExecutor.execute(
                db_session,
                token=tok2,
                action_id=action.id,
                tool_name="_test.custom_rebac",
                resource_id="repo_secret_1",
                arguments={"file_id": "repo_secret_1"},
                user_id=reader.id,
                environment="protected",
                task_id=task.id,
            )
    finally:
        TOOL_CATALOG.pop("_test.custom_rebac", None)
