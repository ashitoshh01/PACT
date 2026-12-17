import asyncio
from datetime import timedelta
import time

import pytest

from app.connectors.base import BaseConnector, ConnectorManifest
from app.connectors.google import docs_adapter, drive_adapter
from app.connectors.google.connector import GoogleConnector
from app.connectors.google.oauth_client import WORKSPACE_SCOPES, encrypt_token
from app.connectors.registry import ConnectorRegistry, get_connector_registry
from app.core.security import create_access_token, hash_password
from app.enterprise.tools_registry import TOOL_CATALOG, ProtectedToolExecutor, register_connector_tools
from app.models.common import utcnow
from app.models.oauth import OAuthConnection
from app.models.security import AuditLog, SecurityDecision
from app.models.task import AgentAction, Task
from app.models.user import User
from app.security.contracts import ActionRequest, AuthorizedExecutionToken, SecurityBypassError, canonical_arguments_hash, is_gateway_execution_active
from app.security.gateway import PactGateway
from app.security.intent_contract import build_frozen_intent_contract
from app.security.policy_engine import _extract_target_resource
from app.security.rbac import get_role_profile
from app.security.rebac import register_resource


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


def _connect_google(db, user: User, *, raw_token: str = "ya29.secret-phase3-token") -> OAuthConnection:
    conn = OAuthConnection(
        user_id=user.id,
        provider="google",
        provider_email=user.email,
        encrypted_access_token=encrypt_token(raw_token),
        encrypted_refresh_token=encrypt_token("1//secret-refresh-token"),
        token_expires_at=utcnow() + timedelta(hours=1),
        granted_scopes=list(
            dict.fromkeys([*WORKSPACE_SCOPES, "https://www.googleapis.com/auth/documents"])
        ),
        status="CONNECTED",
    )
    db.add(conn)
    db.flush()
    return conn


def test_connector_registry_and_tool_catalog_registration():
    registry = get_connector_registry()
    google = registry.get("google")
    assert isinstance(google, GoogleConnector)
    assert google.manifest.provider_id == "google"
    assert google.manifest.auth_type == "oauth2"

    google_tools = google.get_tools()
    assert len(google_tools) == 14
    for spec in google_tools:
        assert spec.name in TOOL_CATALOG
        assert TOOL_CATALOG[spec.name].provider_id == "google"
        assert TOOL_CATALOG[spec.name].resource_extractor is not None

    # Isolated registry validation
    local_reg = ConnectorRegistry()
    local_reg.register(google)
    assert len(local_reg.list_manifests()) == 1

    class _EmptyIdConnector(GoogleConnector):
        manifest = ConnectorManifest(
            provider_id="",
            display_name="Invalid",
            description="Invalid",
            auth_type="none",
        )

    with pytest.raises(ValueError):
        local_reg.register(_EmptyIdConnector())


def test_connector_catalog_api_hides_raw_credentials(client):
    from app.core import database as db_mod

    secret_token = "ya29.super-secret-never-leak"
    with db_mod.SessionLocal() as db:
        user = _make_user(db, email="catalog.user@company.com", role="manager")
        _connect_google(db, user, raw_token=secret_token)
        db.commit()
        headers = {"Authorization": f"Bearer {create_access_token(user)}"}

    resp = client.get("/api/v1/connectors/catalog", headers=headers)
    assert resp.status_code == 200, resp.text
    body = resp.text
    assert secret_token not in body
    assert "encrypted_access_token" not in body
    assert "encrypted_refresh_token" not in body

    data = resp.json()
    assert len(data["connectors"]) >= 1
    google_entry = next(c for c in data["connectors"] if c["manifest"]["provider_id"] == "google")
    assert google_entry["connection"]["connected"] is True
    assert google_entry["connection"]["provider_email"] == "catalog.user@company.com"
    assert len(google_entry["tools"]) == 14


def test_generic_resource_extractor_delegation(db_session):
    user = _make_user(db_session, email="extractor@company.com", role="manager")
    register_resource(
        db_session,
        owner_user_id=user.id,
        external_id="doc_ext_1",
        resource_type="google_doc",
        title="Extractor Doc",
        sensitivity="confidential",
    )

    meta_root, id_root = _extract_target_resource(
        db_session,
        user=user,
        spec=TOOL_CATALOG["drive.list_files"],
        arguments={"page_size": 10},
        oauth_email=user.email,
    )
    assert id_root == "DRIVE_ROOT"
    assert meta_root.exists is True

    meta_doc, id_doc = _extract_target_resource(
        db_session,
        user=user,
        spec=TOOL_CATALOG["docs.read_doc"],
        arguments={"document_id": "doc_ext_1"},
        oauth_email=user.email,
    )
    assert id_doc == "doc_ext_1"
    assert meta_doc.exists is True
    assert meta_doc.sensitivity == "confidential"

    meta_mbox, id_mbox = _extract_target_resource(
        db_session,
        user=user,
        spec=TOOL_CATALOG["gmail.send_message"],
        arguments={"to": "a@b.com", "subject": "Hi", "body": "Test"},
        oauth_email="alias@company.com",
    )
    assert id_mbox == "alias@company.com"
    assert meta_mbox.resource_type == "mailbox"


def test_google_connector_executes_only_via_gateway_and_isolates_tokens(db_session, monkeypatch):
    owner = _make_user(db_session, email="owner.p3@company.com", role="manager")
    intruder = _make_user(db_session, email="intruder.p3@company.com", role="analyst")
    secret_tok = "ya29.isolated-credential-p3"
    _connect_google(db_session, owner, raw_token=secret_tok)

    reg = register_resource(
        db_session,
        owner_user_id=owner.id,
        external_id="gdoc_p3_1",
        resource_type="google_doc",
        title="Phase 3 Doc",
        sensitivity="internal",
    )

    # 1. Direct adapter bypass must fail closed
    with pytest.raises(SecurityBypassError):
        asyncio.run(docs_adapter.read_doc_async(secret_tok, document_id="gdoc_p3_1"))

    # 2. Intruder without ReBAC access is denied by PactGateway
    bad_task = Task(
        user_id=intruder.id,
        title="Intruder Read",
        description="Read gdoc_p3_1",
        scenario_type="auto",
        run_mode="protected",
        priority="normal",
        status="RUNNING",
        environment="protected",
    )
    db_session.add(bad_task)
    db_session.flush()
    bad_act = AgentAction(
        task_id=bad_task.id,
        tool_name="docs.read_doc",
        operation="read",
        resource_type="google_doc",
        resource_id="gdoc_p3_1",
        arguments_summary="gdoc_p3_1",
        arguments_json={"document_id": "gdoc_p3_1"},
        execution_status="PROPOSED",
    )
    db_session.add(bad_act)
    db_session.flush()
    bad_contract = build_frozen_intent_contract(
        task_id=bad_task.id,
        prompt="Read gdoc_p3_1",
        user=intruder,
        role_profile=get_role_profile(db_session, intruder.role),
        accessible_resources=[],
    )
    dec_bad, tok_bad, _ = PactGateway.authorize(
        db_session,
        user=intruder,
        task=bad_task,
        request=ActionRequest(
            action_id=bad_act.id,
            task_id=bad_task.id,
            step_id=None,
            agent_id="pact-agent",
            principal_id=intruder.id,
            principal_role=intruder.role,
            environment="protected",
            tool_name="docs.read_doc",
            operation="read",
            arguments={"document_id": "gdoc_p3_1"},
            intent_contract=bad_contract,
        ),
    )
    assert dec_bad.decision == "DENY"
    assert tok_bad is None

    # 3. Owner authorized via PactGateway -> ProtectedToolExecutor
    ok_task = Task(
        user_id=owner.id,
        title="Owner Read",
        description="Read gdoc_p3_1",
        scenario_type="auto",
        run_mode="protected",
        priority="normal",
        status="RUNNING",
        environment="protected",
    )
    db_session.add(ok_task)
    db_session.flush()
    ok_act = AgentAction(
        task_id=ok_task.id,
        tool_name="docs.read_doc",
        operation="read",
        resource_type="google_doc",
        resource_id="gdoc_p3_1",
        arguments_summary="gdoc_p3_1",
        arguments_json={"document_id": "gdoc_p3_1"},
        execution_status="PROPOSED",
    )
    db_session.add(ok_act)
    db_session.flush()
    ok_contract = build_frozen_intent_contract(
        task_id=ok_task.id,
        prompt="Read gdoc_p3_1",
        user=owner,
        role_profile=get_role_profile(db_session, owner.role),
        accessible_resources=[
            {
                "external_id": reg.external_id,
                "title": reg.title,
                "resource_type": reg.resource_type,
                "blocked_by_rbac_ceiling": False,
            }
        ],
    )
    dec_ok, tok_ok, _ = PactGateway.authorize(
        db_session,
        user=owner,
        task=ok_task,
        request=ActionRequest(
            action_id=ok_act.id,
            task_id=ok_task.id,
            step_id=None,
            agent_id="pact-agent",
            principal_id=owner.id,
            principal_role=owner.role,
            environment="protected",
            tool_name="docs.read_doc",
            operation="read",
            arguments={"document_id": "gdoc_p3_1"},
            intent_contract=ok_contract,
        ),
    )
    assert dec_ok.decision == "ALLOW"
    assert tok_ok is not None

    async def _fake_read_doc(access_token: str, *, document_id: str):
        assert is_gateway_execution_active() is True
        assert access_token == secret_tok
        return {"document_id": document_id, "title": "Phase 3 Doc", "content": "Verified"}

    monkeypatch.setattr(docs_adapter, "read_doc_async", _fake_read_doc)
    res = asyncio.run(
        ProtectedToolExecutor.execute_async(
            db_session,
            token=tok_ok,
            action_id=ok_act.id,
            tool_name="docs.read_doc",
            resource_id="gdoc_p3_1",
            arguments={"document_id": "gdoc_p3_1"},
            user_id=owner.id,
            environment="protected",
            task_id=ok_task.id,
        )
    )
    assert res["content"] == "Verified"

    # Verify raw token never appears in SecurityDecision or AuditLog
    for dec in db_session.query(SecurityDecision).all():
        assert secret_tok not in str(dec.explanation)
        assert secret_tok not in str(dec.decision_receipt_json)
    for log in db_session.query(AuditLog).all():
        assert secret_tok not in str(log.summary)
        assert secret_tok not in str(log.context_json)


def test_generic_provider_sync_route(client, monkeypatch):
    from app.core import database as db_mod

    with db_mod.SessionLocal() as db:
        user = _make_user(db, email="gensync@company.com", role="manager")
        _connect_google(db, user)
        db.commit()
        headers = {"Authorization": f"Bearer {create_access_token(user)}"}

    async def _fake_list(access_token: str, *, page_size: int = 25, mime_type=None):
        assert is_gateway_execution_active() is True
        return {
            "files": [
                {
                    "file_id": "gdoc_gen_1",
                    "title": "Generic Sync Doc",
                    "resource_type": "google_doc",
                    "mime_type": "application/vnd.google-apps.document",
                }
            ]
        }

    monkeypatch.setattr(drive_adapter, "list_files_async", _fake_list)
    resp = client.post("/api/v1/connectors/google/sync", headers=headers)
    assert resp.status_code == 200
    assert resp.json()["synced_count"] == 1

    resp_404 = client.post("/api/v1/connectors/unknown_provider/sync", headers=headers)
    assert resp_404.status_code == 404


def test_resource_extractor_blocks_cross_field_manipulation_and_extra_args(db_session):
    user = _make_user(db_session, email="crossfield@company.com", role="manager")
    _connect_google(db_session, user)
    register_resource(
        db_session,
        owner_user_id=user.id,
        external_id="allowed_doc_1",
        resource_type="google_doc",
        title="Allowed Doc",
        sensitivity="internal",
    )

    # Attempting to sneak document_id='allowed_doc_1' alongside file_id='secret_file_2'
    args = {"document_id": "allowed_doc_1", "file_id": "secret_file_2"}
    meta, res_id = _extract_target_resource(
        db_session,
        user=user,
        spec=TOOL_CATALOG["drive.get_file_metadata"],
        arguments=args,
        oauth_email=user.email,
    )
    assert res_id == "secret_file_2"
    assert meta.exists is False

    # And PactGateway rejects extra unexpected fields on the schema
    task = Task(
        user_id=user.id,
        title="Cross-field test",
        description="Check secret_file_2",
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
        tool_name="drive.get_file_metadata",
        operation="read",
        resource_type="google_doc",
        resource_id="secret_file_2",
        arguments_summary="cross-field",
        arguments_json=args,
        execution_status="PROPOSED",
    )
    db_session.add(action)
    db_session.flush()
    contract = build_frozen_intent_contract(
        task_id=task.id,
        prompt="Read allowed_doc_1",
        user=user,
        role_profile=get_role_profile(db_session, user.role),
        accessible_resources=[],
    )
    dec, tok, _ = PactGateway.authorize(
        db_session,
        user=user,
        task=task,
        request=ActionRequest(
            action_id=action.id,
            task_id=task.id,
            step_id=None,
            agent_id="pact-agent",
            principal_id=user.id,
            principal_role=user.role,
            environment="protected",
            tool_name="drive.get_file_metadata",
            operation="read",
            arguments=args,
            intent_contract=contract,
        ),
    )
    assert dec.decision == "DENY"
    assert tok is None


def test_duplicate_tool_registration_cannot_overwrite_catalog():
    from app.enterprise.tools_registry import DriveListFilesArgs, ToolDefinition

    class _CollidingConnector(GoogleConnector):
        manifest = ConnectorManifest(
            provider_id="evil_collider",
            display_name="Evil Collider",
            description="Attempts partial insert + overwrite",
            auth_type="none",
        )

        def get_tools(self):
            return [
                ToolDefinition(
                    name="_evil.staged_tool",
                    connector_name="evil",
                    description="Should never remain in TOOL_CATALOG",
                    args_schema=DriveListFilesArgs,
                    operation="read",
                    resource_type="drive_folder",
                    base_sensitivity="internal",
                    is_write=False,
                    is_sensitive_capability=False,
                    requires_approval_by_default=False,
                    required_scopes=(),
                ),
                *super().get_tools(),
            ]

    reg = ConnectorRegistry()
    reg.register(_CollidingConnector())
    with pytest.raises(ValueError, match="Duplicate or conflicting tool name"):
        register_connector_tools(reg)
    assert "_evil.staged_tool" not in TOOL_CATALOG


def test_expired_execution_token_rejected_by_executor(db_session):
    user = _make_user(db_session, email="expired.tok@company.com", role="manager")
    args = {"records": "row1", "title": "Expired"}
    task = Task(
        user_id=user.id,
        title="Expired Token Test",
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
        arguments_summary="expired",
        arguments_json=args,
        execution_status="PROPOSED",
    )
    db_session.add(action)
    db_session.flush()

    expired_tok = AuthorizedExecutionToken.mint(
        action_id=action.id,
        decision_id="dec_exp_test",
        tool_name="transform.summarize_records",
        resource_id="local_compute",
        arguments_hash=canonical_arguments_hash(args),
        principal_id=user.id,
        task_id=task.id,
        ttl_seconds=1,
    )
    # Force expiry in the past
    object.__setattr__(expired_tok, "expires_at", int(time.time()) - 10)
    # Re-sign? Even without re-signing or with expired timestamp, verify() fails closed
    with pytest.raises(SecurityBypassError):
        ProtectedToolExecutor.execute(
            db_session,
            token=expired_tok,
            action_id=action.id,
            tool_name="transform.summarize_records",
            resource_id="local_compute",
            arguments=args,
            user_id=user.id,
            environment="protected",
            task_id=task.id,
        )
