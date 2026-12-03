from typing import Optional

from sqlalchemy.orm import Session

from app.models.common import utcnow
from app.models.security import AuditLog
from app.models.task import Task


def enable_task_containment(db: Session, task: Task, reason: str) -> bool:
    """Apply task-scoped containment if not already contained; returns True if newly contained."""
    already_contained = task.is_contained
    task.is_contained = True
    if not task.containment_reason:
        task.containment_reason = reason
    db.flush()
    return not already_contained


def restore_task_containment(
    db: Session,
    *,
    task: Task,
    restored_by_user_id: str,
    restored_by_email: str,
    comment: Optional[str] = None,
) -> Task:
    """Restore access on a contained task with an explicit audit log entry."""
    task.is_contained = False
    if task.status == "CONTAINED":
        task.status = "COMPLETED"
        if task.completed_at is None:
            task.completed_at = utcnow()
    note = comment or "Authorized human reviewer restored sensitive capability access."
    task.containment_reason = f"Restored by {restored_by_email}: {note}"

    db.add(
        AuditLog(
            user_id=restored_by_user_id,
            environment=task.environment,
            task_id=task.id,
            event_type="CONTAINMENT_RESTORED",
            actor=restored_by_email,
            resource_type="task",
            resource_id=task.id,
            decision="ALLOW",
            risk_score=10,
            reason_codes=["HUMAN_CONTAINMENT_RESTORE"],
            summary=f"Human reviewer restored access for contained task {task.id}.",
            context_json={"comment": note},
        )
    )
    db.flush()
    return task
