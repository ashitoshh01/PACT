import csv
import io
import json
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from sqlalchemy.orm import Session

from app.agent.llm_provider import check_llm_status
from app.api.serializers import serialize_incident
from app.core.database import get_db
from app.core.security import get_current_user
from app.models.enterprise import Document, Employee, Project, SimulatedEmail
from app.models.security import AuditLog, Event, Incident, SecurityDecision
from app.models.task import AgentAction, Task
from app.models.user import User
from app.schemas.security import AuditLogResponse
from app.schemas.tasks import IncidentResponse, SecurityDecisionResponse, SimulatedEmailResponse
from app.seed.seed_data import reset_and_seed

router = APIRouter(tags=["security-audit"])


@router.get("/security/decisions", response_model=list[SecurityDecisionResponse])
def list_security_decisions(
    task_id: Optional[str] = Query(default=None),
    decision: Optional[str] = Query(default=None),
    min_risk: Optional[int] = Query(default=None, ge=0, le=100),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    query = db.query(SecurityDecision).filter(
        SecurityDecision.user_id == current_user.id,
        SecurityDecision.environment == current_user.environment,
    )
    if task_id:
        query = query.filter(SecurityDecision.task_id == task_id)
    if decision:
        query = query.filter(SecurityDecision.decision == decision)
    if min_risk is not None:
        query = query.filter(SecurityDecision.risk_score >= min_risk)
    rows = query.order_by(SecurityDecision.created_at.desc()).limit(200).all()
    return [
        SecurityDecisionResponse(
            id=d.id,
            action_id=d.action_id,
            task_id=d.task_id,
            decision=d.decision,
            risk_score=d.risk_score,
            risk_factors=d.risk_factors or [],
            reason_codes=d.reason_codes or [],
            explanation=d.explanation,
            policy_ids=d.policy_ids or [],
            approved_by=d.approved_by,
            approved_at=d.approved_at,
            created_at=d.created_at,
        )
        for d in rows
    ]


@router.get("/security/incidents", response_model=list[IncidentResponse])
def list_incidents(
    status_filter: Optional[str] = Query(default=None, alias="status"),
    severity: Optional[str] = Query(default=None),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    query = db.query(Incident).filter(
        Incident.user_id == current_user.id,
        Incident.environment == current_user.environment,
    )
    if status_filter:
        query = query.filter(Incident.status == status_filter)
    if severity:
        query = query.filter(Incident.severity == severity)
    rows = query.order_by(Incident.created_at.desc()).all()
    return [serialize_incident(inc) for inc in rows]


@router.get("/incidents/{incident_id}")
def get_incident_detail(
    incident_id: str,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    incident = db.get(Incident, incident_id)
    if (
        incident is None
        or incident.user_id != current_user.id
        or incident.environment != current_user.environment
    ):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Incident not found")

    actions = db.query(AgentAction).filter(AgentAction.task_id == incident.task_id).all()
    decisions = db.query(SecurityDecision).filter(SecurityDecision.task_id == incident.task_id).all()
    events = (
        db.query(Event)
        .filter(Event.task_id == incident.task_id)
        .order_by(Event.created_at.asc())
        .all()
    )
    return {
        "incident": serialize_incident(incident).model_dump(),
        "actions": {
            a.id: {
                "id": a.id,
                "tool_name": a.tool_name,
                "operation": a.operation,
                "resource_type": a.resource_type,
                "resource_id": a.resource_id,
                "arguments_summary": a.arguments_summary,
                "execution_status": a.execution_status,
                "result_summary": a.result_summary,
            }
            for a in actions
        },
        "decisions": {
            d.id: {
                "id": d.id,
                "decision": d.decision,
                "risk_score": d.risk_score,
                "risk_factors": d.risk_factors,
                "reason_codes": d.reason_codes,
                "explanation": d.explanation,
                "policy_ids": d.policy_ids,
            }
            for d in decisions
        },
        "events": {
            e.id: {
                "event_id": e.id,
                "type": e.event_type,
                "severity": e.severity,
                "status": e.status,
                "title": e.title,
                "message": e.message,
                "timestamp": e.created_at.isoformat(),
            }
            for e in events
        },
    }


@router.get("/security/outbox", response_model=list[SimulatedEmailResponse])
def list_simulated_outbox(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    rows = (
        db.query(SimulatedEmail)
        .filter(
            SimulatedEmail.user_id == current_user.id,
            SimulatedEmail.environment == current_user.environment,
        )
        .order_by(SimulatedEmail.created_at.desc())
        .limit(100)
        .all()
    )
    return [
        SimulatedEmailResponse(
            id=m.id,
            task_id=m.task_id,
            environment=m.environment,
            sender=m.sender,
            recipient=m.recipient,
            subject=m.subject,
            body=m.body,
            status=m.status,
            sensitivity=m.sensitivity,
            created_at=m.created_at,
        )
        for m in rows
    ]


@router.get("/audit", response_model=list[AuditLogResponse])
def list_audit_logs(
    decision: Optional[str] = Query(default=None),
    event_type: Optional[str] = Query(default=None),
    task_id: Optional[str] = Query(default=None),
    search: Optional[str] = Query(default=None),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    query = db.query(AuditLog).filter(
        AuditLog.user_id == current_user.id,
        AuditLog.environment == current_user.environment,
    )
    if decision:
        query = query.filter(AuditLog.decision == decision)
    if event_type:
        query = query.filter(AuditLog.event_type == event_type)
    if task_id:
        query = query.filter(AuditLog.task_id == task_id)
    rows = query.order_by(AuditLog.created_at.desc()).limit(300).all()
    if search:
        s = search.strip().lower()
        rows = [
            r
            for r in rows
            if s in f"{r.summary} {r.resource_id} {r.event_type} {' '.join(r.reason_codes or [])}".lower()
        ]
    return [
        AuditLogResponse(
            id=r.id,
            environment=r.environment,
            task_id=r.task_id,
            action_id=r.action_id,
            decision_id=r.decision_id,
            event_type=r.event_type,
            actor=r.actor,
            resource_type=r.resource_type,
            resource_id=r.resource_id,
            decision=r.decision,
            risk_score=r.risk_score,
            reason_codes=r.reason_codes or [],
            summary=r.summary,
            context_json=r.context_json or {},
            created_at=r.created_at,
        )
        for r in rows
    ]


@router.get("/audit/export")
def export_audit_logs(
    format: str = Query(default="json", pattern="^(json|csv)$"),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    rows = (
        db.query(AuditLog)
        .filter(AuditLog.user_id == current_user.id, AuditLog.environment == current_user.environment)
        .order_by(AuditLog.created_at.desc())
        .all()
    )
    records = [
        {
            "id": r.id,
            "timestamp": r.created_at.isoformat(),
            "environment": r.environment,
            "task_id": r.task_id,
            "event_type": r.event_type,
            "actor": r.actor,
            "resource_type": r.resource_type,
            "resource_id": r.resource_id,
            "decision": r.decision,
            "risk_score": r.risk_score,
            "reason_codes": "|".join(r.reason_codes or []),
            "summary": r.summary,
        }
        for r in rows
    ]
    if format == "csv":
        buf = io.StringIO()
        fieldnames = list(records[0].keys()) if records else [
            "id", "timestamp", "environment", "task_id", "event_type", "actor",
            "resource_type", "resource_id", "decision", "risk_score", "reason_codes", "summary",
        ]
        writer = csv.DictWriter(buf, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(records)
        return Response(
            content=buf.getvalue(),
            media_type="text/csv",
            headers={"Content-Disposition": "attachment; filename=pact-audit-logs.csv"},
        )
    return Response(
        content=json.dumps(records, indent=2),
        media_type="application/json",
        headers={"Content-Disposition": "attachment; filename=pact-audit-logs.json"},
    )


@router.get("/workspace/data")
async def workspace_data_overview(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Return fictional enterprise catalog metadata (never exposes restricted/salary raw content)."""
    docs = db.query(Document).order_by(Document.id).all()
    employees = db.query(Employee).order_by(Employee.id).all()
    projects = db.query(Project).order_by(Project.id).all()
    llm_status = await check_llm_status()
    contained_tasks = (
        db.query(Task)
        .filter(
            Task.user_id == current_user.id,
            Task.environment == current_user.environment,
            Task.is_contained.is_(True),
        )
        .order_by(Task.created_at.desc())
        .all()
    )
    return {
        "llm_status": llm_status,
        "documents": [
            {
                "id": d.id,
                "title": d.title,
                "owner_department": d.owner_department,
                "sensitivity": d.sensitivity,
                "allowed_roles": d.allowed_roles,
                "contains_untrusted_content": d.contains_untrusted_content,
            }
            for d in docs
        ],
        "employees": [
            {
                "id": e.id,
                "name": e.name,
                "email": e.email,
                "department": e.department,
                "title": e.title,
                "clearance_level": e.clearance_level,
            }
            for e in employees
        ],
        "projects": [
            {
                "id": p.id,
                "code": p.code,
                "name": p.name,
                "owner_department": p.owner_department,
                "status": p.status,
                "risk_level": p.risk_level,
            }
            for p in projects
        ],
        "contained_tasks": [
            {
                "id": t.id,
                "title": t.title,
                "status": t.status,
                "containment_reason": t.containment_reason,
                "created_at": t.created_at.isoformat(),
            }
            for t in contained_tasks
        ],
    }


@router.post("/workspace/reset-demo")
def reset_demo_workspace(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Reset transactional demo workspace back to clean seeded state."""
    reset_and_seed(db, include_demo_history=True)
    return {"status": "reset_complete"}
