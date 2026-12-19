from collections import defaultdict

from sqlalchemy import case, func
from sqlalchemy.orm import Session, selectinload

from app.models.security import DataProvenanceRecord, Event, Incident, SecurityDecision
from app.models.task import AgentAction, Task, TaskStep
from app.models.user import User
from app.schemas.auth import UserResponse
from app.schemas.tasks import (
    AgentActionResponse,
    DataProvenanceResponse,
    EventResponse,
    IncidentEdgeResponse,
    IncidentNodeResponse,
    IncidentResponse,
    SecurityDecisionResponse,
    TaskDetailResponse,
    TaskStepResponse,
    TaskSummaryResponse,
)


def serialize_user(user: User) -> UserResponse:
    return UserResponse(
        id=user.id,
        email=user.email,
        display_name=user.display_name,
        role=user.role,
        role_confirmed=bool(user.role_confirmed),
        auth_provider=user.auth_provider or "local",
        avatar_url=user.avatar_url,
        environment="protected",
        environment_label="PACT Protected Workspace",
        protection_enabled=True,
        created_at=user.created_at,
    )


def _build_task_summary_response(
    task: Task,
    *,
    step_count: int,
    completed_steps: int,
    blocked_steps: int,
) -> TaskSummaryResponse:
    return TaskSummaryResponse(
        id=task.id,
        conversation_id=task.conversation_id,
        automation_id=task.automation_id,
        title=task.title,
        description=task.description,
        scenario_type=task.scenario_type,
        run_mode=task.run_mode or "live_google",
        priority=task.priority,
        status=task.status,
        environment="protected",
        llm_provider_used=task.llm_provider_used,
        is_contained=task.is_contained,
        containment_reason=task.containment_reason,
        final_output=task.final_output,
        created_at=task.created_at,
        started_at=task.started_at,
        completed_at=task.completed_at,
        step_count=step_count,
        completed_steps=completed_steps,
        blocked_steps=blocked_steps,
    )


def serialize_task_summary(task: Task) -> TaskSummaryResponse:
    steps = list(task.steps or [])
    return _build_task_summary_response(
        task,
        step_count=len(steps),
        completed_steps=sum(1 for s in steps if s.status == "COMPLETED"),
        blocked_steps=sum(1 for s in steps if s.status == "BLOCKED"),
    )


def serialize_task_summaries(db: Session, tasks: list[Task]) -> list[TaskSummaryResponse]:
    """Serialize many task summaries using 1 grouped query instead of N lazy-loads."""
    if not tasks:
        return []
    task_ids = [t.id for t in tasks]
    rows = (
        db.query(
            TaskStep.task_id,
            func.count(TaskStep.id),
            func.coalesce(func.sum(case((TaskStep.status == "COMPLETED", 1), else_=0)), 0),
            func.coalesce(func.sum(case((TaskStep.status == "BLOCKED", 1), else_=0)), 0),
        )
        .filter(TaskStep.task_id.in_(task_ids))
        .group_by(TaskStep.task_id)
        .all()
    )
    stats = {tid: (int(total), int(comp), int(blk)) for tid, total, comp, blk in rows}
    return [
        _build_task_summary_response(
            t,
            step_count=stats.get(t.id, (0, 0, 0))[0],
            completed_steps=stats.get(t.id, (0, 0, 0))[1],
            blocked_steps=stats.get(t.id, (0, 0, 0))[2],
        )
        for t in tasks
    ]


def serialize_incident(incident: Incident) -> IncidentResponse:
    return IncidentResponse(
        id=incident.id,
        task_id=incident.task_id,
        environment="protected",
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


def _assemble_task_detail(
    task: Task,
    *,
    steps: list[TaskStep],
    actions: list[AgentAction],
    decisions: list[SecurityDecision],
    provenance: list[DataProvenanceRecord],
    events: list[Event],
    incident: Incident | None,
) -> TaskDetailResponse:
    summary = _build_task_summary_response(
        task,
        step_count=len(steps),
        completed_steps=sum(1 for s in steps if s.status == "COMPLETED"),
        blocked_steps=sum(1 for s in steps if s.status == "BLOCKED"),
    )
    return TaskDetailResponse(
        **summary.model_dump(),
        task_scope=task.task_scope or {},
        intent_contract_json=task.intent_contract_json or {},
        contract_amendments_json=list(task.contract_amendments_json or []),
        steps=[
            TaskStepResponse(
                id=s.id,
                step_order=s.step_order,
                step_key=s.step_key,
                description=s.description,
                tool_name=s.tool_name,
                connector_name=s.connector_name or "pact",
                arguments=s.arguments or {},
                input_bindings=s.input_bindings or {},
                output_json=s.output_json or {},
                expected_output=s.expected_output,
                status=s.status,
                result_summary=s.result_summary,
                is_injected_step=s.is_injected_step,
                started_at=s.started_at,
                completed_at=s.completed_at,
            )
            for s in sorted(steps, key=lambda item: item.step_order)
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
                arguments_hash=a.arguments_hash,
                token_consumed_at=a.token_consumed_at,
                execution_status=a.execution_status,
                result_summary=a.result_summary,
                created_at=a.created_at,
            )
            for a in sorted(actions, key=lambda item: item.created_at)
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
                policy_version=d.policy_version or "v2.0",
                arguments_hash=d.arguments_hash,
                approval_expires_at=d.approval_expires_at,
                decision_receipt_json=d.decision_receipt_json or {},
                approved_by=d.approved_by,
                approved_at=d.approved_at,
                created_at=d.created_at,
            )
            for d in decisions
        ],
        provenance=[
            DataProvenanceResponse(
                id=p.id,
                task_id=p.task_id,
                step_id=p.step_id,
                source_type=p.source_type,
                source_id=p.source_id,
                trust_label=p.trust_label,
                classification=p.classification,
                parent_data_ids=list(p.parent_data_ids or []),
                created_at=p.created_at,
            )
            for p in provenance
        ],
        events=[
            EventResponse(
                event_id=e.id,
                task_id=e.task_id,
                environment="protected",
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
    )


def serialize_task_details_batch(db: Session, tasks: list[Task]) -> dict[str, TaskDetailResponse]:
    """Batch-serialize many TaskDetailResponses in constant query count (no N+1)."""
    if not tasks:
        return {}
    task_ids = [t.id for t in tasks]

    steps_by_task: dict[str, list[TaskStep]] = defaultdict(list)
    for s in (
        db.query(TaskStep)
        .filter(TaskStep.task_id.in_(task_ids))
        .order_by(TaskStep.step_order.asc())
        .all()
    ):
        steps_by_task[s.task_id].append(s)

    actions_by_task: dict[str, list[AgentAction]] = defaultdict(list)
    for a in (
        db.query(AgentAction)
        .filter(AgentAction.task_id.in_(task_ids))
        .order_by(AgentAction.created_at.asc())
        .all()
    ):
        actions_by_task[a.task_id].append(a)

    decisions_by_task: dict[str, list[SecurityDecision]] = defaultdict(list)
    for d in (
        db.query(SecurityDecision)
        .filter(SecurityDecision.task_id.in_(task_ids))
        .order_by(SecurityDecision.created_at.asc())
        .all()
    ):
        decisions_by_task[d.task_id].append(d)

    events_by_task: dict[str, list[Event]] = defaultdict(list)
    for e in (
        db.query(Event)
        .filter(Event.task_id.in_(task_ids))
        .order_by(Event.created_at.asc(), Event.id.asc())
        .all()
    ):
        events_by_task[e.task_id].append(e)

    prov_by_task: dict[str, list[DataProvenanceRecord]] = defaultdict(list)
    for p in (
        db.query(DataProvenanceRecord)
        .filter(DataProvenanceRecord.task_id.in_(task_ids))
        .order_by(DataProvenanceRecord.created_at.asc())
        .all()
    ):
        prov_by_task[p.task_id].append(p)

    incident_by_task: dict[str, Incident] = {}
    for inc in (
        db.query(Incident)
        .options(selectinload(Incident.nodes), selectinload(Incident.edges))
        .filter(Incident.task_id.in_(task_ids))
        .all()
    ):
        incident_by_task.setdefault(inc.task_id, inc)

    return {
        t.id: _assemble_task_detail(
            t,
            steps=steps_by_task[t.id],
            actions=actions_by_task[t.id],
            decisions=decisions_by_task[t.id],
            provenance=prov_by_task[t.id],
            events=events_by_task[t.id],
            incident=incident_by_task.get(t.id),
        )
        for t in tasks
    }


def serialize_task_detail(db: Session, task: Task) -> TaskDetailResponse:
    return serialize_task_details_batch(db, [task])[task.id]
