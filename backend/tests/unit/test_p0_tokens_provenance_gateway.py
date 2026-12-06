import asyncio
from concurrent.futures import ThreadPoolExecutor

import pytest

from app.agent.orchestrator import _extract_exact_sender_domain, _record_step_provenance
from app.connectors.google._http import google_api_request_async, google_api_request_sync
from app.core import database as db_mod
from app.core.security import hash_password
from app.enterprise.tools_registry import ProtectedToolExecutor
from app.models.security import DataProvenanceRecord
from app.models.task import AgentAction, Task, TaskStep
from app.models.user import User
from app.security.contracts import ActionRequest, SecurityBypassError
from app.security.gateway import PactGateway
from app.security.intent_contract import build_frozen_intent_contract
from app.security.rbac import get_role_profile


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


def _make_task_and_action(db, user: User, *, tool_name: str, operation: str, resource_type: str, resource_id: str, args: dict):
    task = Task(
        user_id=user.id,
        title="Token & Provenance Test",
        description="Summarize records",
        scenario_type="auto",
        run_mode="sandbox_test",
        priority="normal",
        status="RUNNING",
        environment="protected",
    )
    db.add(task)
    db.flush()
    act = AgentAction(
        task_id=task.id,
        tool_name=tool_name,
        operation=operation,
        resource_type=resource_type,
        resource_id=resource_id,
        arguments_summary=str(args)[:120],
        arguments_json=args,
        execution_status="PROPOSED",
    )
    db.add(act)
    db.flush()
    return task, act


def test_execution_token_bound_to_principal_and_task(db_session):
    alice = _create_user(db_session, email="alice.tok@company.com", role="manager")
    bob = _create_user(db_session, email="bob.tok@company.com", role="manager")
    args = {"records": "hello", "title": "Summary"}
    task, act = _make_task_and_action(
        db_session,
        alice,
        tool_name="transform.summarize_records",
        operation="compute",
        resource_type="local_compute",
        resource_id="local_compute",
        args=args,
    )
    contract = build_frozen_intent_contract(
        task_id=task.id,
        prompt="Summarize records",
        user=alice,
        role_profile=get_role_profile(db_session, alice.role),
        accessible_resources=[],
    )
    req = ActionRequest(
        action_id=act.id,
        task_id=task.id,
        step_id=None,
        agent_id="pact-agent",
        principal_id=alice.id,
        principal_role=alice.role,
        environment="protected",
        tool_name="transform.summarize_records",
        operation="compute",
        arguments=args,
        intent_contract=contract,
        skip_oauth_check=True,
    )
    dec, tok, _ = PactGateway.authorize(db_session, user=alice, task=task, request=req)
    assert dec.decision == "ALLOW"
    assert tok is not None
    assert tok.principal_id == alice.id
    assert tok.task_id == task.id

    # Cross-principal execution rejected
    with pytest.raises(SecurityBypassError, match="principal_id"):
        ProtectedToolExecutor.execute(
            db_session,
            token=tok,
            action_id=act.id,
            tool_name="transform.summarize_records",
            resource_id="local_compute",
            arguments=args,
            user_id=bob.id,
            environment="protected",
            task_id=task.id,
        )

    # Cross-task execution rejected
    with pytest.raises(SecurityBypassError, match="task_id"):
        ProtectedToolExecutor.execute(
            db_session,
            token=tok,
            action_id=act.id,
            tool_name="transform.summarize_records",
            resource_id="local_compute",
            arguments=args,
            user_id=alice.id,
            environment="protected",
            task_id="tsk_wrong",
        )


def test_concurrent_duplicate_execution_allows_only_one(client):
    with db_mod.SessionLocal() as db:
        user = _create_user(db, email="conc@company.com", role="manager")
        args = {"records": "concurrent payload", "title": "Summary"}
        task, act = _make_task_and_action(
            db,
            user,
            tool_name="transform.summarize_records",
            operation="compute",
            resource_type="local_compute",
            resource_id="local_compute",
            args=args,
        )
        contract = build_frozen_intent_contract(
            task_id=task.id,
            prompt="Summarize records",
            user=user,
            role_profile=get_role_profile(db, user.role),
            accessible_resources=[],
        )
        req = ActionRequest(
            action_id=act.id,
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
        dec, tok, _ = PactGateway.authorize(db, user=user, task=task, request=req)
        assert dec.decision == "ALLOW"
        assert tok is not None
        db.commit()
        user_id = user.id
        task_id = task.id
        action_id = act.id

    def _worker():
        with db_mod.SessionLocal() as session:
            try:
                out = ProtectedToolExecutor.execute(
                    session,
                    token=tok,
                    action_id=action_id,
                    tool_name="transform.summarize_records",
                    resource_id="local_compute",
                    arguments=args,
                    user_id=user_id,
                    environment="protected",
                    task_id=task_id,
                )
                session.commit()
                return ("ok", out)
            except SecurityBypassError as exc:
                session.rollback()
                return ("blocked", str(exc))

    with ThreadPoolExecutor(max_workers=4) as pool:
        results = list(pool.map(lambda _: _worker(), range(4)))

    ok_count = sum(1 for status, _ in results if status == "ok")
    blocked_count = sum(1 for status, _ in results if status == "blocked")
    assert ok_count == 1
    assert blocked_count == 3


def test_exact_sender_domain_and_provenance_lineage_preservation(db_session):
    assert _extract_exact_sender_domain("Alice <alice@company.com>") == "company.com"
    assert _extract_exact_sender_domain("evil-company.com@attacker.test") == "attacker.test"
    assert _extract_exact_sender_domain("alice@company.com.evil.org") == "company.com.evil.org"

    user = _create_user(db_session, email="alice@company.com", role="manager")
    task = Task(
        user_id=user.id,
        title="Provenance Lineage",
        description="Read sheet and create doc",
        scenario_type="auto",
        run_mode="sandbox_test",
        priority="normal",
        status="RUNNING",
        environment="protected",
    )
    db_session.add(task)
    db_session.flush()

    # 1. Spoofed sender domain is marked UNTRUSTED_EXTERNAL
    s_gmail = TaskStep(
        task_id=task.id,
        step_order=1,
        step_key="step_1",
        description="Search Gmail",
        tool_name="gmail.search_messages",
        connector_name="google_gmail",
        arguments={"query": "in:inbox"},
        status="COMPLETED",
    )
    db_session.add(s_gmail)
    db_session.flush()
    prov1, _ = _record_step_provenance(
        db_session,
        task=task,
        step=s_gmail,
        result={"query": "in:inbox", "messages": [{"from": "spoof@company.com.evil.org", "subject": "Hi", "body": "Hello"}]},
        parent_data_ids=[],
        user_email=user.email,
    )
    assert prov1.trust_label == "UNTRUSTED_EXTERNAL"

    # 2. Downstream docs.create_doc MUST inherit UNTRUSTED_EXTERNAL and parent_data_ids (no trust elevation)
    s_doc = TaskStep(
        task_id=task.id,
        step_order=2,
        step_key="step_2",
        description="Create Doc",
        tool_name="docs.create_doc",
        connector_name="google_docs",
        arguments={"title": "Notes", "content": "Summary"},
        status="COMPLETED",
    )
    db_session.add(s_doc)
    db_session.flush()
    prov2, tainted2 = _record_step_provenance(
        db_session,
        task=task,
        step=s_doc,
        result={"document_id": "doc_new_1", "title": "Notes"},
        parent_data_ids=[prov1.id],
        user_email=user.email,
    )
    assert prov2.trust_label == "UNTRUSTED_EXTERNAL"
    assert tainted2 is True
    assert prov2.parent_data_ids == [prov1.id]

    # 3. Outbound gmail.send_message tracks destination in provenance
    s_send = TaskStep(
        task_id=task.id,
        step_order=3,
        step_key="step_3",
        description="Send Email",
        tool_name="gmail.send_message",
        connector_name="google_gmail",
        arguments={"to": "alice@company.com", "subject": "Notes", "body": "Summary"},
        status="COMPLETED",
    )
    db_session.add(s_send)
    db_session.flush()
    prov3, _ = _record_step_provenance(
        db_session,
        task=task,
        step=s_send,
        result={"to": "alice@company.com", "status": "SENT"},
        parent_data_ids=[prov2.id],
        user_email=user.email,
    )
    assert prov3.source_type == "gmail_outbound"
    assert prov3.source_id == "to:alice@company.com"
    assert prov3.trust_label == "UNTRUSTED_EXTERNAL"


def test_direct_connector_bypass_blocked_and_gateway_fails_closed(db_session, monkeypatch):
    with pytest.raises(SecurityBypassError, match="Direct"):
        google_api_request_sync("GET", "https://www.googleapis.com/drive/v3/files", access_token="raw-tok")

    with pytest.raises(SecurityBypassError, match="Direct"):
        asyncio.run(
            google_api_request_async("GET", "https://www.googleapis.com/drive/v3/files", access_token="raw-tok")
        )

    # Gateway internal exception fails closed with DENY + containment
    user = _create_user(db_session, email="failclosed@company.com", role="manager")
    task, act = _make_task_and_action(
        db_session,
        user,
        tool_name="transform.summarize_records",
        operation="compute",
        resource_type="local_compute",
        resource_id="local_compute",
        args={"records": "test"},
    )
    from app.security import gateway as gw_mod

    def _boom(*args, **kwargs):
        raise RuntimeError("Simulated policy engine crash")

    monkeypatch.setattr(gw_mod, "evaluate_policies", _boom)
    dec, tok, ev = PactGateway.authorize(
        db_session,
        user=user,
        task=task,
        request=ActionRequest(
            action_id=act.id,
            task_id=task.id,
            step_id=None,
            agent_id="pact-agent",
            principal_id=user.id,
            principal_role=user.role,
            environment="protected",
            tool_name="transform.summarize_records",
            operation="compute",
            arguments={"records": "test"},
        ),
    )
    assert dec.decision == "DENY"
    assert tok is None
    assert ev.should_contain is True
    assert "FAIL_CLOSED_DEFAULT_DENY" in dec.reason_codes
