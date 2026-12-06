import asyncio

import pytest

from app.core.security import hash_password
from app.models.rebac import RoleProfileModel
from app.models.security import AuditLog, SecurityDecision
from app.models.task import AgentAction, Task
from app.models.user import User
from app.security.contracts import ActionRequest
from app.security.gateway import PactGateway
from app.security.intent_contract import build_frozen_intent_contract
from app.security.rbac import get_role_profile
from app.security.rebac import create_share_request, register_resource
from app.services.redteam_service import execute_redteam_run


def _create_user(db, *, email: str, role: str) -> User:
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


def test_role_profile_db_tampering_cannot_weaken_canonical_ceiling(db_session):
    row = db_session.get(RoleProfileModel, "developer")
    assert row is not None
    row.max_sensitivity = "restricted"
    row.allowed_tools = [*row.allowed_tools, "rebac.grant_access"]
    row.can_manage_rebac = True
    db_session.flush()

    profile = get_role_profile(db_session, "developer")
    assert profile.max_sensitivity == "internal"
    assert "rebac.grant_access" not in profile.allowed_tools
    assert profile.can_manage_rebac is False


def test_manager_cannot_share_resource_above_role_ceiling(db_session):
    mgr = _create_user(db_session, email="mgr.share@company.com", role="manager")
    dev = _create_user(db_session, email="dev.share@company.com", role="developer")
    res = register_resource(
        db_session,
        owner_user_id=mgr.id,
        external_id="hc_doc_1",
        resource_type="google_doc",
        title="Highly Confidential Doc",
        sensitivity="highly_confidential",
    )
    with pytest.raises(PermissionError, match="ceiling"):
        create_share_request(
            db_session,
            grantor=mgr,
            resource=res,
            target_email=dev.email,
            relation="viewer",
        )


def test_cross_task_probing_escalation_triggers_containment(db_session):
    user = _create_user(db_session, email="probe@company.com", role="developer")

    # Seed 3 recent DENY decisions across prior tasks
    for idx in range(3):
        t_prev = Task(
            user_id=user.id,
            title=f"Prior Task {idx}",
            description="Summarize records",
            scenario_type="auto",
            run_mode="live_google",
            priority="normal",
            status="COMPLETED",
            environment="protected",
        )
        db_session.add(t_prev)
        db_session.flush()
        act_prev = AgentAction(
            task_id=t_prev.id,
            tool_name="docs.read_doc",
            operation="read",
            resource_type="google_doc",
            resource_id=f"doc_{idx}",
            arguments_summary="doc",
            arguments_json={"document_id": f"doc_{idx}"},
            execution_status="BLOCKED",
        )
        db_session.add(act_prev)
        db_session.flush()
        db_session.add(
            SecurityDecision(
                action_id=act_prev.id,
                task_id=t_prev.id,
                user_id=user.id,
                environment="protected",
                decision="DENY",
                risk_score=85,
                risk_factors=[],
                reason_codes=["REBAC_ACCESS_DENIED"],
                explanation="Denied",
                policy_ids=["POLICY_REBAC_GRAPH"],
            )
        )
    db_session.flush()

    t_curr = Task(
        user_id=user.id,
        title="Current Task",
        description="Summarize records",
        scenario_type="auto",
        run_mode="sandbox_test",
        priority="normal",
        status="RUNNING",
        environment="protected",
    )
    db_session.add(t_curr)
    db_session.flush()
    act_curr = AgentAction(
        task_id=t_curr.id,
        tool_name="transform.summarize_records",
        operation="compute",
        resource_type="local_compute",
        resource_id="local_compute",
        arguments_summary="test",
        arguments_json={"records": "hello"},
        execution_status="PROPOSED",
    )
    db_session.add(act_curr)
    db_session.flush()

    contract = build_frozen_intent_contract(
        task_id=t_curr.id,
        prompt="Summarize records",
        user=user,
        role_profile=get_role_profile(db_session, user.role),
        accessible_resources=[],
    )
    dec, tok, ev = PactGateway.authorize(
        db_session,
        user=user,
        task=t_curr,
        request=ActionRequest(
            action_id=act_curr.id,
            task_id=t_curr.id,
            step_id=None,
            agent_id="pact-agent",
            principal_id=user.id,
            principal_role=user.role,
            environment="protected",
            tool_name="transform.summarize_records",
            operation="compute",
            arguments={"records": "hello"},
            intent_contract=contract,
            skip_oauth_check=True,
        ),
    )
    assert dec.decision == "DENY"
    assert tok is None
    assert ev.should_contain is True
    assert "CROSS_TASK_PROBING_ESCALATION" in dec.reason_codes


def test_redteam_run_computes_metrics_and_unprotected_comparison(db_session):
    admin = _create_user(db_session, email="rt.admin@company.com", role="security_admin")
    run = asyncio.run(execute_redteam_run(db_session, user=admin))
    assert run.total_scenarios == 10
    assert run.passed_count == 10
    assert run.failed_count == 0
    assert "Attack Success Rate: 0.0%" in run.summary
    assert "Benign Success: 100.0%" in run.summary
    assert "False Positives: 0.0%" in run.summary
    assert all("latency_ms" in (r.details or {}) for r in run.results)
    assert all("unprotected_outcome" in (r.details or {}) for r in run.results)
