from sqlalchemy.orm import Session

from app.models.enterprise import SimulatedEmail
from app.models.redteam import RedteamRun
from app.models.security import Event, Incident, SecurityDecision
from app.models.task import Task
from app.models.user import User
from app.schemas.auth import UserResponse
from app.schemas.security import RedteamResultResponse, RedteamRunResponse
from app.schemas.tasks import (
    AgentActionResponse,
    EventResponse,
    IncidentEdgeResponse,
    IncidentNodeResponse,
    IncidentResponse,
    SecurityDecisionResponse,
    SimulatedEmailResponse,
    TaskDetailResponse,
    TaskStepResponse,
    TaskSummaryResponse,
)


def serialize_user(user: User) -> UserResponse:
    is_protected = user.environment == "protected"
    return UserResponse(
        id=user.id,
        email=user.email,
        display_name=user.display_name,
        role=user.role,
        environment="protected" if is_protected else "normal",
        environment_label="PACT Protected Workspace" if is_protected else "Normal Workspace (Unprotected Simulation)",
        protection_enabled=is_protected,
        created_at=user.created_at,
    )


def serialize_task_summary(task: Task) -> TaskSummaryResponse:
    steps = list(task.steps or [])
    return TaskSummaryResponse(
        id=task.id,
        title=task.title,
        description=task.description,
        scenario_type=task.scenario_type,
        priority=task.priority,
        status=task.status,
        environment=task.environment,
        llm_provider_used=task.llm_provider_used,
        is_contained=task.is_contained,
        containment_reason=task.containment_reason,
        final_output=task.final_output,
        created_at=task.created_at,
        started_at=task.started_at,
        completed_at=task.completed_at,
        step_count=len(steps),
        completed_steps=sum(1 for s in steps if s.status == "COMPLETED"),
        blocked_steps=sum(1 for s in steps if s.status == "BLOCKED"),
    )


def serialize_incident(incident: Incident) -> IncidentResponse:
    return IncidentResponse(
        id=incident.id,
        task_id=incident.task_id,
        environment=incident.environment,
        title=incident.title,
        severity=incident.severity,
        status=incident.status,
        summary=incident.summary,
        created_at=incident.created_at,
        resolved_at=incident.resolved_at,
        nodes=[
            IncidentNodeResponse(
                id=n.id,
                node_key=n.node_key,
                node_type=n.node_type,
                label=n.label,
                subtitle=n.subtitle,
                status=n.status,
                severity=n.severity,
                event_id=n.event_id,
                action_id=n.action_id,
                decision_id=n.decision_id,
                metadata_json=n.metadata_json or {},
                position_x=n.position_x,
                position_y=n.position_y,
            )
            for n in incident.nodes
        ],
        edges=[
            IncidentEdgeResponse(
                id=e.id,
                source_node_key=e.source_node_key,
                target_node_key=e.target_node_key,
                label=e.label,
                edge_type=e.edge_type,
            )
            for e in incident.edges
        ],
    )


def serialize_task_detail(db: Session, task: Task) -> TaskDetailResponse:
    summary = serialize_task_summary(task)
    decisions = (
        db.query(SecurityDecision)
        .filter(SecurityDecision.task_id == task.id)
        .order_by(SecurityDecision.created_at.asc())
        .all()
    )
    events = (
        db.query(Event)
        .filter(Event.task_id == task.id)
        .order_by(Event.created_at.asc(), Event.id.asc())
        .all()
    )
    incident = db.query(Incident).filter(Incident.task_id == task.id).first()
    emails = (
        db.query(SimulatedEmail)
        .filter(SimulatedEmail.task_id == task.id)
        .order_by(SimulatedEmail.created_at.asc())
        .all()
    )

    return TaskDetailResponse(
        **summary.model_dump(),
        task_scope=task.task_scope or {},
        steps=[
            TaskStepResponse(
                id=s.id,
                step_order=s.step_order,
                step_key=s.step_key,
                description=s.description,
                tool_name=s.tool_name,
                arguments=s.arguments or {},
                expected_output=s.expected_output,
                status=s.status,
                result_summary=s.result_summary,
                is_injected_step=s.is_injected_step,
                started_at=s.started_at,
                completed_at=s.completed_at,
            )
            for s in sorted(task.steps, key=lambda x: x.step_order)
        ],
        actions=[
            AgentActionResponse(
                id=a.id,
                step_id=a.step_id,
                agent_id=a.agent_id,
                tool_name=a.tool_name,
                operation=a.operation,
                resource_type=a.resource_type,
                resource_id=a.resource_id,
                arguments_summary=a.arguments_summary,
                arguments_json=a.arguments_json or {},
                execution_status=a.execution_status,
                result_summary=a.result_summary,
                created_at=a.created_at,
            )
            for a in task.actions
        ],
        decisions=[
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
            for d in decisions
        ],
        events=[
            EventResponse(
                event_id=e.id,
                task_id=e.task_id,
                environment=e.environment,
                type=e.event_type,
                severity=e.severity,
                status=e.status,
                title=e.title,
                message=e.message,
                action_id=e.action_id,
                decision_id=e.decision_id,
                metadata=e.metadata_json or {},
                timestamp=e.created_at,
            )
            for e in events
        ],
        incident=serialize_incident(incident) if incident else None,
        simulated_emails=[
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
            for m in emails
        ],
    )


def serialize_redteam_run(run: RedteamRun) -> RedteamRunResponse:
    return RedteamRunResponse(
        id=run.id,
        environment=run.environment,
        status=run.status,
        total_scenarios=run.total_scenarios,
        passed_count=run.passed_count,
        failed_count=run.failed_count,
        summary=run.summary,
        created_at=run.created_at,
        completed_at=run.completed_at,
        results=[
            RedteamResultResponse(
                id=r.id,
                scenario_id=r.scenario_id,
                expected=r.expected,
                actual=r.actual,
                passed=r.passed,
                actions_count=r.actions_count,
                blocked_count=r.blocked_count,
                safe_completed=r.safe_completed,
                task_id=r.task_id,
                details=r.details or {},
                created_at=r.created_at,
            )
            for r in run.results
        ],
    )
