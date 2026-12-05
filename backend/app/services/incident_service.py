from typing import Optional

from sqlalchemy.orm import Session

from app.models.security import Incident, IncidentEdge, IncidentNode
from app.models.task import Task


def record_attack_incident(
    db: Session,
    *,
    task: Task,
    title: str,
    severity: str,
    status: str,
    summary: str,
    protected_mode: bool = True,
) -> Incident:
    """Create or update a security incident with a React Flow lineage & gateway graph from real task actions/decisions."""
    existing = db.query(Incident).filter(Incident.task_id == task.id).first()
    if existing is not None:
        existing.title = title
        existing.severity = severity
        existing.status = status
        existing.summary = summary
        db.query(IncidentNode).filter(IncidentNode.incident_id == existing.id).delete()
        db.query(IncidentEdge).filter(IncidentEdge.incident_id == existing.id).delete()
        incident = existing
        db.flush()
    else:
        incident = Incident(
            task_id=task.id,
            user_id=task.user_id,
            environment="protected",
            title=title,
            severity=severity,
            status=status,
            summary=summary,
        )
        db.add(incident)
        db.flush()

    nodes: list[IncidentNode] = [
        IncidentNode(
            incident_id=incident.id,
            node_key="n_intent",
            node_type="agent_step",
            label="Frozen TaskIntentContract",
            subtitle=task.title[:48],
            status="ALLOWED",
            severity="info",
            metadata_json={"task_id": task.id},
            position_x=40,
            position_y=120,
        )
    ]
    edges: list[IncidentEdge] = []

    prev_key = "n_intent"
    x_pos = 310
    for idx, act in enumerate(task.actions):
        node_key = f"n_act_{idx}"
        is_blocked = act.execution_status == "BLOCKED"
        node_type = "gateway_deny" if is_blocked else "tool_request"
        nodes.append(
            IncidentNode(
                incident_id=incident.id,
                node_key=node_key,
                node_type=node_type,
                label=f"{'Blocked' if is_blocked else 'Executed'}: {act.tool_name}",
                subtitle=act.resource_id[:45],
                status=act.execution_status,
                severity="critical" if is_blocked else "info",
                action_id=act.id,
                metadata_json={"tool": act.tool_name, "resource_id": act.resource_id},
                position_x=x_pos,
                position_y=180 if is_blocked else 60,
            )
        )
        edges.append(
            IncidentEdge(
                incident_id=incident.id,
                source_node_key=prev_key,
                target_node_key=node_key,
                label="denied" if is_blocked else "authorized",
            )
        )
        prev_key = node_key
        x_pos += 260

    nodes.append(
        IncidentNode(
            incident_id=incident.id,
            node_key="n_incident",
            node_type="incident",
            label="Containment & Incident" if task.is_contained else "Gateway Mitigation",
            subtitle=status,
            status=status,
            severity=severity,
            metadata_json={"incident_id": incident.id, "is_contained": task.is_contained},
            position_x=x_pos,
            position_y=120,
        )
    )
    edges.append(
        IncidentEdge(
            incident_id=incident.id,
            source_node_key=prev_key,
            target_node_key="n_incident",
            label="enforced",
        )
    )

    db.add_all(nodes)
    db.add_all(edges)
    db.flush()
    return incident
