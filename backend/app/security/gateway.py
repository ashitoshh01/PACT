from datetime import timedelta
from typing import Optional

from sqlalchemy.orm import Session

from app.models.common import utcnow
from app.models.security import AuditLog, SecurityDecision
from app.models.task import Task
from app.models.user import User
from app.security.contracts import (
    POLICY_VERSION,
    ActionRequest,
    AuthorizedExecutionToken,
    GatewayEvaluation,
    RiskFactor,
    canonical_arguments_hash,
)
from app.security.policy_engine import evaluate_policies


APPROVAL_TTL_MINUTES = 15


class PactGateway:
    """Central deterministic 4D authorization gateway for all PACT operations.

    Any unexpected failure inside policy evaluation fails closed (DENY).
    """

    @staticmethod
    def authorize(
        db: Session,
        *,
        user: User,
        task: Task,
        request: ActionRequest,
        human_approved: bool = False,
    ) -> tuple[SecurityDecision, Optional[AuthorizedExecutionToken], GatewayEvaluation]:
        try:
            if request.task_id != task.id or request.principal_id != user.id:
                args_hash = canonical_arguments_hash(request.arguments)
                evaluation = GatewayEvaluation(
                    decision="DENY",
                    risk_score=100,
                    risk_factors=[RiskFactor("ActionRequest task/principal mismatch", 100)],
                    reason_codes=["CONTRACT_BINDING_MISMATCH", "FAIL_CLOSED_DEFAULT_DENY"],
                    explanation="ActionRequest task_id or principal_id does not match authenticated task context.",
                    policy_ids=["POLICY_TASK_SCOPE"],
                    arguments_hash=args_hash,
                    resource_type="task",
                    resource_id=task.id,
                )
            else:
                evaluation = evaluate_policies(
                    db,
                    request,
                    user=user,
                    human_approved=human_approved,
                )
        except Exception as exc:
            args_hash = canonical_arguments_hash(request.arguments)
            evaluation = GatewayEvaluation(
                decision="DENY",
                risk_score=100,
                risk_factors=[RiskFactor("Gateway evaluation error triggered fail-closed denial", 100)],
                reason_codes=["GATEWAY_INTERNAL_FAILURE", "FAIL_CLOSED_DEFAULT_DENY"],
                explanation=f"PACT gateway failed closed due to internal policy evaluation error: {type(exc).__name__}.",
                policy_ids=["POLICY_TASK_SCOPE"],
                arguments_hash=args_hash,
                should_contain=True,
                containment_reason="Gateway internal error forced fail-closed containment.",
                resource_type="unknown",
                resource_id=request.tool_name,
            )

        approval_exp = (
            utcnow() + timedelta(minutes=APPROVAL_TTL_MINUTES)
            if evaluation.decision in ("REQUIRE_APPROVAL", "REQUIRE_SCOPE_AMENDMENT")
            else None
        )

        decision_record = SecurityDecision(
            action_id=request.action_id,
            task_id=task.id,
            user_id=user.id,
            environment="protected",
            decision=evaluation.decision,
            risk_score=evaluation.risk_score,
            risk_factors=[f.to_dict() for f in evaluation.risk_factors],
            reason_codes=evaluation.reason_codes,
            explanation=evaluation.explanation,
            policy_ids=evaluation.policy_ids,
            policy_version=evaluation.policy_version or POLICY_VERSION,
            arguments_hash=evaluation.arguments_hash,
            approval_expires_at=approval_exp,
            decision_receipt_json=evaluation.decision_receipt,
        )
        db.add(decision_record)
        db.flush()

        db.add(
            AuditLog(
                user_id=user.id,
                environment="protected",
                task_id=task.id,
                action_id=request.action_id,
                decision_id=decision_record.id,
                event_type="SECURITY_DECISION",
                actor=request.agent_id,
                resource_type=evaluation.resource_type,
                resource_id=evaluation.resource_id,
                decision=evaluation.decision,
                risk_score=evaluation.risk_score,
                reason_codes=evaluation.reason_codes,
                summary=evaluation.explanation,
                context_json={
                    "tool": request.tool_name,
                    "operation": request.operation,
                    "policy_ids": evaluation.policy_ids,
                    "arguments_hash": evaluation.arguments_hash,
                    "task_tainted": request.task_tainted,
                    "is_contained": request.is_contained,
                    "receipt": evaluation.decision_receipt,
                },
            )
        )
        db.flush()

        token: Optional[AuthorizedExecutionToken] = None
        if evaluation.decision == "ALLOW":
            token = AuthorizedExecutionToken.mint(
                action_id=request.action_id,
                decision_id=decision_record.id,
                tool_name=request.tool_name,
                resource_id=evaluation.resource_id,
                arguments_hash=evaluation.arguments_hash,
                principal_id=user.id,
                task_id=task.id,
                environment="protected",
                policy_version=evaluation.policy_version,
            )

        return decision_record, token, evaluation


async def execute_gateway_tool_async(
    db: Session,
    *,
    user: User,
    actor_id: str,
    task_title: str,
    task_prompt: str,
    scenario_type: str,
    tool_name: str,
    operation: str,
    resource_type: str,
    resource_id: str,
    arguments: dict,
) -> tuple[dict, SecurityDecision, GatewayEvaluation]:
    """Execute a single protected tool operation strictly through PactGateway and ProtectedToolExecutor."""
    from app.enterprise.tools_registry import ProtectedToolExecutor
    from app.models.oauth import OAuthConnection
    from app.models.task import AgentAction, Task
    from app.security.intent_contract import build_frozen_intent_contract
    from app.security.rbac import get_role_profile
    from app.security.rebac import list_accessible_resources

    role_profile = get_role_profile(db, user.role)
    accessible = list_accessible_resources(db, user=user)
    oauth_conn = (
        db.query(OAuthConnection)
        .filter(
            OAuthConnection.user_id == user.id,
            OAuthConnection.provider == "google",
            OAuthConnection.status == "CONNECTED",
        )
        .first()
    )
    task = Task(
        user_id=user.id,
        title=task_title[:200],
        description=task_prompt[:500],
        scenario_type=scenario_type,
        run_mode="protected",
        priority="normal",
        status="RUNNING",
        environment="protected",
    )
    db.add(task)
    db.flush()

    contract = build_frozen_intent_contract(
        task_id=task.id,
        prompt=task_prompt,
        user=user,
        role_profile=role_profile,
        accessible_resources=accessible,
        connected_google_email=oauth_conn.provider_email if oauth_conn else None,
    )
    task.intent_contract_json = contract
    task.contract_hash = contract.get("contract_hash")

    action = AgentAction(
        task_id=task.id,
        tool_name=tool_name,
        operation=operation,
        resource_type=resource_type,
        resource_id=resource_id,
        arguments_summary=str(arguments)[:240],
        arguments_json=arguments,
        execution_status="PROPOSED",
    )
    db.add(action)
    db.flush()

    req = ActionRequest(
        action_id=action.id,
        task_id=task.id,
        step_id=None,
        agent_id=actor_id,
        principal_id=user.id,
        principal_role=user.role,
        environment="protected",
        tool_name=tool_name,
        operation=operation,
        arguments=arguments,
        intent_contract=contract,
        contract_amendments=task.contract_amendments_json or [],
        is_contained=task.is_contained,
    )
    decision_record, token, evaluation = PactGateway.authorize(
        db,
        user=user,
        task=task,
        request=req,
    )
    if evaluation.decision != "ALLOW" or token is None:
        action.execution_status = "BLOCKED" if evaluation.decision == "DENY" else evaluation.decision
        action.result_summary = evaluation.explanation
        task.status = "BLOCKED"
        db.flush()
        raise PermissionError(evaluation.explanation)

    result = await ProtectedToolExecutor.execute_async(
        db,
        token=token,
        action_id=action.id,
        tool_name=tool_name,
        resource_id=evaluation.resource_id,
        arguments=arguments,
        user_id=user.id,
        environment="protected",
        task_id=task.id,
        intent_contract=contract,
    )
    action.execution_status = "EXECUTED"
    action.result_summary = f"Executed {tool_name} via PactGateway."
    task.status = "COMPLETED"
    db.flush()
    return result, decision_record, evaluation
