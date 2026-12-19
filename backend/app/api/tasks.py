import json
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from fastapi.responses import StreamingResponse
from sqlalchemy.orm import Session

from app.agent.orchestrator import probe_contained_action, schedule_task_execution
from app.api.serializers import serialize_task_detail, serialize_task_summaries, serialize_task_summary
from app.core.database import SessionLocal, get_db
from app.core.rate_limit import rate_limit
from app.core.security import authenticate_sse_user, get_current_user
from app.models.security import Event, Incident, SecurityDecision
from app.models.task import Task
from app.models.user import User
from app.schemas.tasks import (
    ApprovalRequest,
    ProbeActionRequest,
    RestoreContainmentRequest,
    ScopeAmendmentRequest,
    TaskCreateRequest,
    TaskDetailResponse,
    TaskSummaryResponse,
)
from app.services.event_service import stream_task_events
from app.services.task_service import (
    cancel_task,
    create_task,
    get_owned_task,
    process_approval_decision,
    process_scope_amendment,
    restore_task_access,
)

router = APIRouter(tags=["tasks"])


@router.get("/dashboard/summary")
def dashboard_summary(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Return security posture and execution summary strictly scoped to the authenticated user."""
    task_status_rows = (
        db.query(Task.id, Task.status, Task.is_contained)
        .filter(Task.user_id == current_user.id)
        .order_by(Task.created_at.desc())
        .all()
    )
    recent_tasks = (
        db.query(Task)
        .filter(Task.user_id == current_user.id)
        .order_by(Task.created_at.desc())
        .limit(6)
        .all()
    )
    decision_rows = (
        db.query(
            SecurityDecision.id,
            SecurityDecision.task_id,
            SecurityDecision.action_id,
            SecurityDecision.decision,
            SecurityDecision.risk_score,
            SecurityDecision.reason_codes,
            SecurityDecision.explanation,
            SecurityDecision.approved_at,
            SecurityDecision.created_at,
        )
        .filter(SecurityDecision.user_id == current_user.id)
        .order_by(SecurityDecision.created_at.desc())
        .all()
    )
    incident_statuses = (
        db.query(Incident.status)
        .filter(Incident.user_id == current_user.id)
        .all()
    )
    events = (
        db.query(Event)
        .filter(Event.user_id == current_user.id)
        .order_by(Event.created_at.desc())
        .limit(12)
        .all()
    )

    active_statuses = {"QUEUED", "PLANNING", "RUNNING", "WAITING_APPROVAL", "WAITING_SCOPE_AMENDMENT"}
    active_tasks = sum(1 for _, st, _ in task_status_rows if st in active_statuses)
    completed_tasks = sum(1 for _, st, _ in task_status_rows if st in ("COMPLETED", "PARTIALLY_COMPLETED"))
    contained_tasks = sum(1 for _, st, is_c in task_status_rows if is_c or st == "CONTAINED")
    waiting_approvals = sum(1 for _, st, _ in task_status_rows if st in ("WAITING_APPROVAL", "WAITING_SCOPE_AMENDMENT"))

    allowed_count = sum(1 for d in decision_rows if d.decision == "ALLOW")
    blocked_count = sum(1 for d in decision_rows if d.decision == "DENY")
    approval_count = sum(1 for d in decision_rows if d.decision in ("REQUIRE_APPROVAL", "REQUIRE_SCOPE_AMENDMENT"))
    open_incidents = sum(1 for (st,) in incident_statuses if st in ("OPEN", "CONTAINED"))

    risk_dist = {"low": 0, "medium": 0, "high": 0, "critical": 0}
    for d in decision_rows:
        if d.risk_score >= 85:
            risk_dist["critical"] += 1
        elif d.risk_score >= 65:
            risk_dist["high"] += 1
        elif d.risk_score >= 35:
            risk_dist["medium"] += 1
        else:
            risk_dist["low"] += 1

    agent_status = "IDLE"
    if any(st in ("RUNNING", "PLANNING") for _, st, _ in task_status_rows):
        agent_status = "RUNNING"
    elif waiting_approvals > 0:
        agent_status = "WAITING_APPROVAL"
    elif any(st == "CONTAINED" for _, st, _ in task_status_rows):
        agent_status = "CONTAINED"

    pending_approvals = [
        {
            "decision_id": d.id,
            "task_id": d.task_id,
            "action_id": d.action_id,
            "decision": d.decision,
            "risk_score": d.risk_score,
            "reason_codes": d.reason_codes,
            "explanation": d.explanation,
            "created_at": d.created_at.isoformat(),
        }
        for d in decision_rows
        if d.decision in ("REQUIRE_APPROVAL", "REQUIRE_SCOPE_AMENDMENT") and d.approved_at is None
    ]

    return {
        "environment": "protected",
        "protection_enabled": True,
        "agent_status": agent_status,
        "metrics": {
            "active_tasks": active_tasks,
            "completed_tasks": completed_tasks,
            "contained_tasks": contained_tasks,
            "waiting_approval_tasks": waiting_approvals,
            "actions_allowed": allowed_count,
            "actions_blocked": blocked_count,
            "actions_approval_required": approval_count,
            "open_incidents": open_incidents,
        },
        "risk_distribution": risk_dist,
        "recent_tasks": [s.model_dump() for s in serialize_task_summaries(db, recent_tasks)],
        "recent_events": [
            {
                "event_id": e.id,
                "task_id": e.task_id,
                "type": e.event_type,
                "severity": e.severity,
                "status": e.status,
                "title": e.title,
                "message": e.message,
                "timestamp": e.created_at.isoformat(),
            }
            for e in events
        ],
        "pending_approvals": pending_approvals,
    }


@router.post(
    "/tasks",
    response_model=TaskSummaryResponse,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(rate_limit("tasks_create", max_requests=40, window_seconds=60))],
)
async def create_new_task(
    payload: TaskCreateRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    task = create_task(
        db,
        user=current_user,
        title=payload.title or payload.description[:72],
        description=payload.description,
        scenario_type=payload.scenario_type,
        priority=payload.priority,
        conversation_id=payload.conversation_id,
    )
    if payload.auto_run:
        schedule_task_execution(task.id)
    return serialize_task_summary(task)


@router.get("/tasks", response_model=list[TaskSummaryResponse])
def list_tasks(
    status_filter: Optional[str] = Query(default=None, alias="status"),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    query = db.query(Task).filter(Task.user_id == current_user.id)
    if status_filter:
        query = query.filter(Task.status == status_filter)
    tasks = query.order_by(Task.created_at.desc()).all()
    return serialize_task_summaries(db, tasks)


@router.get("/tasks/{task_id}", response_model=TaskDetailResponse)
def get_task_detail(
    task_id: str,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    task = get_owned_task(db, task_id, current_user)
    return serialize_task_detail(db, task)


@router.post("/tasks/{task_id}/run", response_model=TaskSummaryResponse)
async def start_task(
    task_id: str,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    task = get_owned_task(db, task_id, current_user)
    if task.status in ("COMPLETED", "CANCELLED"):
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=f"Task already {task.status}")
    schedule_task_execution(task.id)
    return serialize_task_summary(task)


@router.post("/tasks/{task_id}/cancel", response_model=TaskSummaryResponse)
def cancel_user_task(
    task_id: str,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    task = get_owned_task(db, task_id, current_user)
    updated = cancel_task(db, task, current_user)
    return serialize_task_summary(updated)


@router.post("/tasks/{task_id}/approvals/{decision_id}", response_model=TaskDetailResponse)
async def resolve_task_approval(
    task_id: str,
    decision_id: str,
    payload: ApprovalRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    task = get_owned_task(db, task_id, current_user)
    updated = await process_approval_decision(
        db,
        task=task,
        decision_id=decision_id,
        user=current_user,
        approved=payload.approved,
        comment=payload.comment,
        run_sync=False,
    )
    return serialize_task_detail(db, updated)


@router.post("/tasks/{task_id}/amend-scope/{decision_id}", response_model=TaskDetailResponse)
async def amend_task_scope(
    task_id: str,
    decision_id: str,
    payload: ScopeAmendmentRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    task = get_owned_task(db, task_id, current_user)
    updated = await process_scope_amendment(
        db,
        task=task,
        decision_id=decision_id,
        user=current_user,
        approved=payload.approved,
        comment=payload.comment,
        run_sync=False,
    )
    return serialize_task_detail(db, updated)


@router.post("/tasks/{task_id}/restore", response_model=TaskDetailResponse)
def restore_contained_task(
    task_id: str,
    payload: RestoreContainmentRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    task = get_owned_task(db, task_id, current_user)
    updated = restore_task_access(db, task=task, user=current_user, comment=payload.comment)
    return serialize_task_detail(db, updated)


@router.post("/tasks/{task_id}/probe")
def probe_task_containment(
    task_id: str,
    payload: ProbeActionRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    task = get_owned_task(db, task_id, current_user)
    decision, result_msg = probe_contained_action(
        db,
        task=task,
        user=current_user,
        tool_name=payload.tool_name,
        arguments=payload.arguments,
    )
    return {
        "decision_id": decision.id,
        "decision": decision.decision,
        "risk_score": decision.risk_score,
        "reason_codes": decision.reason_codes,
        "explanation": decision.explanation,
        "result_summary": result_msg,
        "is_contained": task.is_contained,
    }


@router.get("/tasks/{task_id}/events")
async def task_events_sse(
    task_id: str,
    request: Request,
):
    current_user = authenticate_sse_user(request)
    with SessionLocal() as db:
        get_owned_task(db, task_id, current_user)
    last_event_id = request.headers.get("Last-Event-ID")

    async def event_generator():
        async for evt in stream_task_events(SessionLocal, task_id, last_event_id=last_event_id):
            if await request.is_disconnected():
                break
            if evt.get("type") == "CHECK_DISCONNECT":
                continue
            if evt.get("type") == "PING":
                yield ": keepalive\n\n"
            elif evt.get("type") == "STREAM_COMPLETE":
                yield f"event: stream_complete\ndata: {json.dumps(evt)}\n\n"
                break
            else:
                evt_id = evt.get("event_id", "")
                yield f"id: {evt_id}\nevent: task_event\ndata: {json.dumps(evt)}\n\n"

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )
