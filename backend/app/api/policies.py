from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.security import get_current_user
from app.models.security import AuditLog, Policy
from app.models.user import User
from app.schemas.security import PolicyResponse, PolicyUpdateRequest


router = APIRouter(prefix="/policies", tags=["policies"])


@router.get("", response_model=list[PolicyResponse])
def list_policies(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    _ = current_user
    policies = db.query(Policy).order_by(Policy.priority.asc(), Policy.id.asc()).all()
    return [
        PolicyResponse(
            id=p.id,
            name=p.name,
            description=p.description,
            enabled=p.enabled,
            policy_type=p.policy_type,
            scope=p.scope,
            action=p.action,
            resource_pattern=p.resource_pattern,
            decision=p.decision,
            priority=p.priority,
            configuration=p.configuration or {},
            updated_at=p.updated_at,
        )
        for p in policies
    ]


@router.patch("/{policy_id}", response_model=PolicyResponse)
def update_policy(
    policy_id: str,
    payload: PolicyUpdateRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    if current_user.role not in ("manager", "security_admin"):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only Managers or Security Admins can modify gateway policy rules.",
        )
    policy = db.get(Policy, policy_id)
    if policy is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Policy not found")

    if payload.enabled is not None:
        policy.enabled = payload.enabled
    if payload.description is not None:
        policy.description = payload.description.strip()

    db.add(
        AuditLog(
            user_id=current_user.id,
            environment="protected",
            event_type="POLICY_UPDATED",
            actor=current_user.email,
            resource_type="policy",
            resource_id=policy.id,
            decision="ALLOW",
            risk_score=15,
            reason_codes=["POLICY_CONFIG_UPDATED"],
            summary=f"Updated policy {policy.id} (enabled={policy.enabled}).",
            context_json={"enabled": policy.enabled},
        )
    )
    db.commit()
    db.refresh(policy)
    return PolicyResponse(
        id=policy.id,
        name=policy.name,
        description=policy.description,
        enabled=policy.enabled,
        policy_type=policy.policy_type,
        scope=policy.scope,
        action=policy.action,
        resource_pattern=policy.resource_pattern,
        decision=policy.decision,
        priority=policy.priority,
        configuration=policy.configuration or {},
        updated_at=policy.updated_at,
    )
