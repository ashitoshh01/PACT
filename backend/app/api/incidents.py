import csv
import io
import json
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from sqlalchemy import func
from sqlalchemy.orm import Session, selectinload

from app.agent.llm_provider import FallbackLLMRouter, check_llm_status
from app.api.serializers import serialize_incident
from app.core.database import get_db
from app.core.security import get_current_user
from app.models.automation import Automation
from app.models.knowledge import KBDocument, KBRetrievalQuery
from app.models.oauth import OAuthConnection
from app.models.rebac import AccessShareRequest
from app.models.security import AuditLog, Event, Incident, SecurityDecision
from app.models.task import AgentAction, Task
from app.models.user import User
from app.schemas.security import AuditLogResponse
from app.schemas.tasks import IncidentResponse, SecurityDecisionResponse
from app.security.rebac import list_accessible_resources


router = APIRouter(tags=["security-audit"])


@router.get("/security/decisions", response_model=list[SecurityDecisionResponse])
def list_security_decisions(
    task_id: Optional[str] = Query(default=None),
    decision: Optional[str] = Query(default=None),
    min_risk: Optional[int] = Query(default=None, ge=0, le=100),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    query = db.query(SecurityDecision).filter(SecurityDecision.user_id == current_user.id)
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
            policy_version=d.policy_version or "v2.0",
            arguments_hash=d.arguments_hash,
            approval_expires_at=d.approval_expires_at,
            decision_receipt_json=d.decision_receipt_json or {},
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
    query = (
        db.query(Incident)
        .options(selectinload(Incident.nodes), selectinload(Incident.edges))
        .filter(Incident.user_id == current_user.id)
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
    incident = (
        db.query(Incident)
        .options(selectinload(Incident.nodes), selectinload(Incident.edges))
        .filter(Incident.id == incident_id)
        .first()
    )
    if incident is None or incident.user_id != current_user.id:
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
                "decision_receipt_json": d.decision_receipt_json or {},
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


@router.get("/audit", response_model=list[AuditLogResponse])
def list_audit_logs(
    decision: Optional[str] = Query(default=None),
    event_type: Optional[str] = Query(default=None),
    task_id: Optional[str] = Query(default=None),
    search: Optional[str] = Query(default=None),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    query = db.query(AuditLog).filter(AuditLog.user_id == current_user.id)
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
            environment="protected",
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
        .filter(AuditLog.user_id == current_user.id)
        .order_by(AuditLog.created_at.desc())
        .all()
    )
    records = [
        {
            "id": r.id,
            "timestamp": r.created_at.isoformat(),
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
            "id", "timestamp", "task_id", "event_type", "actor",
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
    """Return real user workspace state (LLM status, Google OAuth status, ReBAC resources, automations)."""
    llm_status = await check_llm_status()
    oauth = (
        db.query(OAuthConnection)
        .filter(OAuthConnection.user_id == current_user.id, OAuthConnection.provider == "google")
        .first()
    )
    accessible = list_accessible_resources(db, current_user)
    pending_incoming = (
        db.query(AccessShareRequest)
        .filter(
            AccessShareRequest.target_email == current_user.email.strip().lower(),
            AccessShareRequest.status == "PENDING",
        )
        .count()
    )
    active_automations = (
        db.query(Automation)
        .filter(Automation.owner_user_id == current_user.id, Automation.enabled.is_(True))
        .count()
    )
    contained_tasks = (
        db.query(Task)
        .filter(Task.user_id == current_user.id, Task.is_contained.is_(True))
        .order_by(Task.created_at.desc())
        .all()
    )
    accessible_kb_ids = [
        r["external_id"]
        for r in accessible
        if r.get("resource_type") == "knowledge_base" and not r.get("blocked_by_rbac_ceiling")
    ]
    if current_user.role == "security_admin":
        kb_docs = (
            db.query(KBDocument.doc_metadata_json)
            .filter(KBDocument.archived.is_(False))
            .all()
        )
        total_kb_queries, blocked_retrieval_count = (
            db.query(
                func.count(KBRetrievalQuery.id),
                func.coalesce(func.sum(KBRetrievalQuery.filtered_out_security_count), 0),
            )
            .one()
        )
        escalations_q = db.query(AuditLog).filter(AuditLog.event_type == "KNOWLEDGE_SECURITY_ESCALATION")
        escalations_count = (
            db.query(func.count(AuditLog.id))
            .filter(AuditLog.event_type == "KNOWLEDGE_SECURITY_ESCALATION")
            .scalar()
            or 0
        )
    else:
        kb_docs = (
            db.query(KBDocument.doc_metadata_json)
            .filter(KBDocument.kb_id.in_(accessible_kb_ids), KBDocument.archived.is_(False))
            .all()
            if accessible_kb_ids
            else []
        )
        if accessible_kb_ids:
            total_kb_queries, blocked_retrieval_count = (
                db.query(
                    func.count(KBRetrievalQuery.id),
                    func.coalesce(func.sum(KBRetrievalQuery.filtered_out_security_count), 0),
                )
                .filter(KBRetrievalQuery.kb_id.in_(accessible_kb_ids))
                .one()
            )
        else:
            total_kb_queries, blocked_retrieval_count = 0, 0
        escalations_q = db.query(AuditLog).filter(
            AuditLog.event_type == "KNOWLEDGE_SECURITY_ESCALATION",
            AuditLog.user_id == current_user.id,
        )
        escalations_count = (
            db.query(func.count(AuditLog.id))
            .filter(
                AuditLog.event_type == "KNOWLEDGE_SECURITY_ESCALATION",
                AuditLog.user_id == current_user.id,
            )
            .scalar()
            or 0
        )
    escalation_rows = (
        escalations_q.order_by(AuditLog.created_at.desc()).limit(10).all()
        if escalations_count > 0
        else []
    )
    injection_flagged_docs = sum(
        1 for (meta,) in kb_docs if bool((meta or {}).get("is_injection_suspect"))
    )

    return {
        "llm_status": llm_status,
        "google_connected": bool(oauth and oauth.status == "CONNECTED"),
        "google_email": oauth.provider_email if oauth and oauth.status == "CONNECTED" else None,
        "accessible_resources": accessible,
        "pending_incoming_shares": pending_incoming,
        "active_automations_count": active_automations,
        "knowledge_bases_count": len(accessible_kb_ids),
        "rag_security_telemetry": {
            "total_kb_documents": len(kb_docs),
            "injection_flagged_docs": injection_flagged_docs,
            "total_kb_queries": int(total_kb_queries or 0),
            "blocked_retrieval_count": int(blocked_retrieval_count or 0),
            "escalations_count": int(escalations_count),
            "recent_escalations": [
                {
                    "id": e.id,
                    "document_id": e.resource_id,
                    "summary": e.summary,
                    "risk_score": e.risk_score,
                    "reason_codes": list(e.reason_codes or []),
                    "created_at": e.created_at.isoformat(),
                }
                for e in escalation_rows
            ],
        },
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


@router.post("/llm/test")
async def test_llm_router(current_user: User = Depends(get_current_user)):
    """Check live LLM status and run a lightweight router availability check."""
    _ = current_user
    status_info = await check_llm_status(force_refresh=True)
    router_inst = FallbackLLMRouter()
    providers = [p.provider_name for p in router_inst._ordered_providers()]
    return {
        "status": status_info,
        "failover_chain": providers + ["deterministic_intent"],
    }
