from typing import Optional

from sqlalchemy.orm import Session

from app.models.security import AuditLog, SecurityDecision
from app.models.task import Task
from app.models.user import User
from app.security.contracts import ActionRequest, AuthorizedExecutionToken, GatewayEvaluation, RiskFactor
from app.security.policy_engine import evaluate_policies


class PactGateway:
    """Central deterministic authorization gateway for PACT Protected Workspace.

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
            evaluation = evaluate_policies(
                db,
                request,
                principal_email=user.email,
                human_approved=human_approved,
            )
        except Exception as exc:
            # Security invariant: gateway failure MUST fail closed.
            evaluation = GatewayEvaluation(
                decision="DENY",
                risk_score=100,
                risk_factors=[RiskFactor("Gateway evaluation error triggered fail-closed denial", 100)],
                reason_codes=["GATEWAY_INTERNAL_FAILURE", "FAIL_CLOSED_DEFAULT_DENY"],
                explanation=f"PACT gateway failed closed due to internal policy evaluation error: {type(exc).__name__}.",
                policy_ids=["POLICY_TASK_SCOPE"],
                should_contain=True,
                containment_reason="Gateway internal error forced fail-closed containment.",
                resource_type="unknown",
                resource_id=request.tool_name,
            )

        decision_record = SecurityDecision(
            action_id=request.action_id,
            task_id=task.id,
            user_id=user.id,
            environment=user.environment,
            decision=evaluation.decision,
            risk_score=evaluation.risk_score,
            risk_factors=[f.to_dict() for f in evaluation.risk_factors],
            reason_codes=evaluation.reason_codes,
            explanation=evaluation.explanation,
            policy_ids=evaluation.policy_ids,
        )
        db.add(decision_record)
        db.flush()

        db.add(
            AuditLog(
                user_id=user.id,
                environment=user.environment,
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
                    "task_tainted": request.task_tainted,
                    "is_contained": request.is_contained,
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
                environment=user.environment,
            )

        return decision_record, token, evaluation
