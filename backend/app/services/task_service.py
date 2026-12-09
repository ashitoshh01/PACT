from datetime import timezone
from typing import Optional

from fastapi import HTTPException, status
from sqlalchemy.orm import Session

from app.agent.orchestrator import run_task_to_completion, schedule_task_execution
from app.agent.planner import build_task_contract_and_catalog
from app.core.config import get_settings
from app.models.common import utcnow
from app.models.security import AuditLog, SecurityDecision
from app.models.task import AgentAction, Task, TaskStep
from app.models.user import User
from app.security.containment import restore_task_containment
from app.security.contracts import canonical_arguments_hash
from app.security.intent_contract import create_authorized_amendment
from app.services.event_service import emit_event


def _as_utc(dt):
    if dt is None:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def create_task(
    db: Session,
    *,
    user: User,
    title: str,
    description: str,
    scenario_type: str = "auto",
    priority: str = "normal",
    conversation_id: Optional[str] = None,
    automation_id: Optional[str] = None,
    run_mode: str = "live_google",
    pinned_kb_ids: Optional[list[str]] = None,
) -> Task:
    """Create a user-scoped task with a frozen TaskIntentContract."""
    task = Task(
        user_id=user.id,
        conversation_id=conversation_id,
        automation_id=automation_id,
        title=title.strip() or description.strip()[:80] or "Agent Task",
        description=description.strip(),
        scenario_type=scenario_type,
        run_mode=run_mode,
        priority=priority,
        status="QUEUED",
        environment="protected",
        llm_provider_used=get_settings().effective_primary_llm,
    )
    db.add(task)
    db.flush()

    contract, _ = build_task_contract_and_catalog(
        db,
        task_id=task.id,
        user=user,
        prompt=task.description,
        conversation_id=conversation_id,
        pinned_kb_ids=pinned_kb_ids,
    )
    task.intent_contract_json = contract
    task.task_scope = {**contract, "pinned_kb_ids": list(pinned_kb_ids or [])}
    db.flush()

    emit_event(
        db,
        task_id=task.id,
        user_id=user.id,
        environment="protected",
        event_type="TASK_CREATED",
        severity="info",
        status="QUEUED",
        title="Task created with frozen TaskIntentContract",
        message=f"Queued '{task.title}' under PACT 4D Gateway.",
        metadata={"priority": priority, "contract_hash": contract.get("contract_hash")},
    )
    db.commit()
    return task


def get_owned_task(db: Session, task_id: str, user: User) -> Task:
    task = db.get(Task, task_id)
    if task is None or task.user_id != user.id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Task not found")
    return task


def cancel_task(db: Session, task: Task, user: User) -> Task:
    if task.status in ("COMPLETED", "FAILED", "CANCELLED"):
        return task
    task.status = "CANCELLED"
    task.completed_at = utcnow()
    for step in task.steps:
        if step.status in ("PENDING", "RUNNING", "WAITING_APPROVAL", "WAITING_SCOPE_AMENDMENT"):
            step.status = "SKIPPED"
    emit_event(
        db,
        task_id=task.id,
        user_id=user.id,
        environment="protected",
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
    """Cryptographically verify approval expiry & exact arguments_hash before resuming execution."""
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

    now = utcnow()
    if decision.approval_expires_at and _as_utc(decision.approval_expires_at) <= now:
        decision.decision = "DENY"
        decision.approved_at = now
        db.commit()
        raise HTTPException(status_code=status.HTTP_410_GONE, detail="Approval window expired; action denied.")

    action = db.get(AgentAction, decision.action_id)
    step = db.get(TaskStep, action.step_id) if action and action.step_id else None

    # Exact-argument binding check against post-pause tampering
    if approved and action is not None and decision.arguments_hash:
        current_hash = canonical_arguments_hash(action.arguments_json or {})
        if current_hash != decision.arguments_hash:
            decision.decision = "DENY"
            decision.approved_by = user.id
            decision.approved_at = now
            action.execution_status = "BLOCKED"
            action.result_summary = "Blocked: action arguments mutated after approval pause (hash mismatch)."
            if step:
                step.status = "BLOCKED"
                step.completed_at = now
            db.add(
                AuditLog(
                    user_id=user.id,
                    environment="protected",
                    task_id=task.id,
                    action_id=decision.action_id,
                    decision_id=decision.id,
                    event_type="APPROVAL_HASH_MISMATCH",
                    actor=user.email,
                    resource_type=action.resource_type,
                    resource_id=action.resource_id,
                    decision="DENY",
                    risk_score=100,
                    reason_codes=["APPROVAL_ARGUMENT_TAMPER_DETECTED"],
                    summary="Arguments hash mismatch detected during approval verification; failed closed.",
                    context_json={"expected_hash": decision.arguments_hash, "actual_hash": current_hash},
                )
            )
            db.commit()
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Action arguments changed since approval was requested; failed closed.",
            )

    decision.approved_by = user.id
    decision.approved_at = now
    note = comment or ("Approved once by human reviewer." if approved else "Denied by human reviewer.")

    db.add(
        AuditLog(
            user_id=user.id,
            environment="protected",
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
            context_json={"comment": note, "arguments_hash": decision.arguments_hash},
        )
    )

    if approved:
        decision.decision = "ALLOW"
        emit_event(
            db,
            task_id=task.id,
            user_id=user.id,
            environment="protected",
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
                db, task.id, step_delay=0.0, approved_step_id=step.id if step else None
            )
        else:
            schedule_task_execution(task.id, approved_step_id=step.id if step else None)
    else:
        decision.decision = "DENY"
        if step:
            step.status = "BLOCKED"
            step.completed_at = now
            step.result_summary = f"Human reviewer denied action: {note}"
        if action:
            action.execution_status = "BLOCKED"
            action.result_summary = note
        for rem in task.steps:
            if rem.status == "PENDING":
                rem.status = "SKIPPED"
        task.status = "PARTIALLY_COMPLETED"
        task.completed_at = now
        task.final_output = f"Task stopped after human reviewer denied action ({note})."
        emit_event(
            db,
            task_id=task.id,
            user_id=user.id,
            environment="protected",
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


async def process_scope_amendment(
    db: Session,
    *,
    task: Task,
    decision_id: str,
    user: User,
    approved: bool,
    comment: Optional[str] = None,
    run_sync: bool = False,
) -> Task:
    """Explicitly amend a frozen TaskIntentContract when paused at WAITING_SCOPE_AMENDMENT."""
    decision = db.get(SecurityDecision, decision_id)
    if (
        decision is None
        or decision.task_id != task.id
        or decision.user_id != user.id
        or decision.decision != "REQUIRE_SCOPE_AMENDMENT"
    ):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Pending scope amendment not found")

    if decision.approved_at is not None:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Scope amendment already processed")

    if task.is_contained:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Task is under active containment; restore containment before amending scope.",
        )

    now = utcnow()
    if decision.approval_expires_at and _as_utc(decision.approval_expires_at) <= now:
        decision.decision = "DENY"
        decision.approved_at = now
        db.commit()
        raise HTTPException(status_code=status.HTTP_410_GONE, detail="Scope amendment window expired; action denied.")

    action = db.get(AgentAction, decision.action_id)
    step = db.get(TaskStep, action.step_id) if action and action.step_id else None
    decision.approved_by = user.id
    decision.approved_at = now

    suggestion = (decision.decision_receipt_json or {}).get("amendment_suggestion") or {}
    note = comment or ("User approved scope amendment." if approved else "User declined scope amendment.")

    if approved:
        try:
            amendment_entry = create_authorized_amendment(
                contract=task.intent_contract_json or {},
                task_id=task.id,
                approved_by=user.email,
                approved_by_user_id=user.id,
                approved_by_role=user.role,
                decision_id=decision.id,
                amendment_type="human_approval",
                added_operation=suggestion.get("added_operation"),
                added_resource_id=suggestion.get("added_resource_id"),
                added_destination=suggestion.get("added_destination"),
                comment=note,
            )
        except (ValueError, PermissionError) as exc:
            decision.decision = "DENY"
            db.commit()
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(exc)) from exc

        decision.decision = "ALLOW"
        amendments = list(task.contract_amendments_json or [])
        amendments.append(amendment_entry)
        task.contract_amendments_json = amendments
        task.status = "RUNNING"
        db.add(
            AuditLog(
                user_id=user.id,
                environment="protected",
                task_id=task.id,
                action_id=decision.action_id,
                decision_id=decision.id,
                event_type="CONTRACT_SCOPE_AMENDED",
                actor=user.email,
                resource_type=action.resource_type if action else "task",
                resource_id=action.resource_id if action else task.id,
                decision="ALLOW",
                risk_score=decision.risk_score,
                reason_codes=["USER_AMENDED_INTENT_CONTRACT"],
                summary=f"User expanded TaskIntentContract scope: {note}",
                context_json=amendment_entry,
            )
        )
        emit_event(
            db,
            task_id=task.id,
            user_id=user.id,
            environment="protected",
            event_type="SCOPE_AMENDED",
            severity="info",
            status="RUNNING",
            title="TaskIntentContract scope amended",
            message=note,
            decision_id=decision.id,
        )
        db.commit()
        if run_sync:
            await run_task_to_completion(
                db, task.id, step_delay=0.0, amended_step_id=step.id if step else None
            )
        else:
            schedule_task_execution(task.id, amended_step_id=step.id if step else None)
    else:
        decision.decision = "DENY"
        if step:
            step.status = "BLOCKED"
            step.completed_at = now
            step.result_summary = f"Scope amendment declined: {note}"
        if action:
            action.execution_status = "BLOCKED"
            action.result_summary = note
        for rem in task.steps:
            if rem.status == "PENDING":
                rem.status = "SKIPPED"
        task.status = "PARTIALLY_COMPLETED"
        task.completed_at = now
        task.final_output = f"Task stopped after declining scope amendment ({note})."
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
    if not task.is_contained:
        return task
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
        environment="protected",
        event_type="CONTAINMENT_RESTORED",
        severity="info",
        status="RESTORED",
        title="Containment lifted by authorized operator",
        message=comment or "Task sensitive capability lock restored.",
        notify=True,
    )
    db.commit()
    db.refresh(task)
    return task
