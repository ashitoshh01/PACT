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
