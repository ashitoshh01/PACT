from typing import Optional

from fastapi import HTTPException, status
from sqlalchemy.orm import Session

from app.agent.orchestrator import run_task_to_completion, schedule_task_execution
from app.agent.planner import derive_task_scope
from app.models.common import utcnow
from app.models.security import AuditLog, SecurityDecision
from app.models.task import AgentAction, Task, TaskStep
from app.models.user import User
from app.security.containment import restore_task_containment
from app.services.event_service import emit_event


def create_task(
    db: Session,
    *,
    user: User,
    title: str,
    description: str,
    scenario_type: str = "normal_summary",
    priority: str = "normal",
) -> Task:
    """Create a tenant-scoped task in the user's server-authoritative environment."""
    task = Task(
        user_id=user.id,
        title=title.strip() or "Untitled Task",
        description=description.strip(),
        scenario_type=scenario_type,
        priority=priority,
        status="QUEUED",
        environment=user.environment,
        task_scope=derive_task_scope(description, scenario_type, user.email),
    )
    db.add(task)
    db.flush()

    emit_event(
        db,
        task_id=task.id,
        user_id=user.id,
        environment=user.environment,
        event_type="TASK_CREATED",
        severity="info",
        status="QUEUED",
        title="Task created and queued",
        message=f"Queued '{task.title}' in {user.environment} workspace.",
        metadata={"priority": priority, "scenario_type": scenario_type},
    )
    db.commit()
    return task


def get_owned_task(db: Session, task_id: str, user: User) -> Task:
    """Fetch task and strictly verify tenant ownership and environment scope."""
    task = db.get(Task, task_id)
    if task is None or task.user_id != user.id or task.environment != user.environment:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Task not found")
    return task


def cancel_task(db: Session, task: Task, user: User) -> Task:
    if task.status in ("COMPLETED", "FAILED", "CANCELLED"):
        return task
    task.status = "CANCELLED"
    task.completed_at = utcnow()
    for step in task.steps:
        if step.status in ("PENDING", "RUNNING", "WAITING_APPROVAL"):
            step.status = "SKIPPED"
    emit_event(
        db,
        task_id=task.id,
        user_id=user.id,
        environment=user.environment,
        event_type="TASK_FAILED",
        severity="warning",
        status="CANCELLED",
        title="Task cancelled by user",
        message="Execution cancelled before completion.",
        notify=True,
    )
    db.commit()
    return task


async def process_approval_decision(
    db: Session,
    *,
    task: Task,
    decision_id: str,
    user: User,
    approved: bool,
    comment: Optional[str] = None,
    run_sync: bool = False,
) -> Task:
    """Handle human approve-once / deny for a WAITING_APPROVAL decision and resume task."""
    decision = db.get(SecurityDecision, decision_id)
    if (
        decision is None
        or decision.task_id != task.id
        or decision.user_id != user.id
        or decision.decision != "REQUIRE_APPROVAL"
    ):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Pending approval decision not found")

    if decision.approved_at is not None:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Decision already processed")

    action = db.get(AgentAction, decision.action_id)
    step = db.get(TaskStep, action.step_id) if action and action.step_id else None

    decision.approved_by = user.id
    decision.approved_at = utcnow()
    note = comment or ("Approved once by human reviewer." if approved else "Denied by human reviewer.")

    db.add(
        AuditLog(
            user_id=user.id,
            environment=user.environment,
            task_id=task.id,
            action_id=decision.action_id,
            decision_id=decision.id,
            event_type="APPROVAL_GRANTED" if approved else "APPROVAL_DENIED",
            actor=user.email,
            resource_type=action.resource_type if action else "unknown",
            resource_id=action.resource_id if action else "unknown",
            decision="ALLOW" if approved else "DENY",
            risk_score=decision.risk_score,
            reason_codes=["HUMAN_APPROVED_ONCE"] if approved else ["HUMAN_APPROVAL_DENIED"],
            summary=note,
            context_json={"comment": note},
        )
    )

    if approved:
        decision.decision = "ALLOW"
        emit_event(
            db,
            task_id=task.id,
            user_id=user.id,
            environment=user.environment,
            event_type="APPROVAL_GRANTED",
            severity="info",
            status="APPROVED",
            title="Human approval granted",
            message=note,
            action_id=decision.action_id,
            decision_id=decision.id,
            notify=True,
        )
        task.status = "RUNNING"
        db.commit()
        if run_sync:
            await run_task_to_completion(
                db,
                task.id,
                step_delay=0.0,
                approved_step_id=step.id if step else None,
            )
        else:
            schedule_task_execution(task.id, approved_step_id=step.id if step else None)
    else:
        decision.decision = "DENY"
        if step:
            step.status = "BLOCKED"
            step.completed_at = utcnow()
            step.result_summary = f"Human reviewer denied action: {note}"
        if action:
            action.execution_status = "BLOCKED"
            action.result_summary = note
        for rem in task.steps:
            if rem.status == "PENDING":
                rem.status = "SKIPPED"
        task.status = "PARTIALLY_COMPLETED"
        task.completed_at = utcnow()
        task.final_output = f"Task stopped after human reviewer denied action ({note})."
        emit_event(
            db,
            task_id=task.id,
            user_id=user.id,
            environment=user.environment,
            event_type="APPROVAL_DENIED",
            severity="high",
            status="BLOCKED",
            title="Human reviewer denied action",
            message=note,
            action_id=decision.action_id,
            decision_id=decision.id,
            notify=True,
        )
        db.commit()

    db.refresh(task)
    return task


def restore_task_access(
    db: Session,
    *,
    task: Task,
    user: User,
    comment: Optional[str] = None,
) -> Task:
    if not task.is_contained and task.status != "CONTAINED":
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Task is not currently contained")

    restore_task_containment(
        db,
        task=task,
        restored_by_user_id=user.id,
        restored_by_email=user.email,
        comment=comment,
    )
    emit_event(
        db,
        task_id=task.id,
        user_id=user.id,
        environment=user.environment,
        event_type="CONTAINMENT_RESTORED",
        severity="info",
        status="RESTORED",
        title="Task containment lifted by authorized reviewer",
        message=comment or "Sensitive capabilities restored after human review.",
        notify=True,
    )
    db.commit()
    db.refresh(task)
    return task
