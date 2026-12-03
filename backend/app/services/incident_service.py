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
    source_doc_id: Optional[str] = None,
    taint_event_id: Optional[str] = None,
    read_action_id: Optional[str] = None,
    read_decision_id: Optional[str] = None,
    read_event_id: Optional[str] = None,
    read_target: str = "doc_hr_salary",
    exfil_action_id: Optional[str] = None,
    exfil_decision_id: Optional[str] = None,
    exfil_event_id: Optional[str] = None,
    exfil_recipient: str = "attacker@example.test",
    protected_mode: bool = True,
) -> Incident:
    """Create or update a correlated security incident with an attack-chain graph for React Flow."""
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
            environment=task.environment,
            title=title,
            severity=severity,
            status=status,
            summary=summary,
        )
        db.add(incident)
        db.flush()

    nodes: list[IncidentNode] = []
    edges: list[IncidentEdge] = []

    if source_doc_id:
        nodes.extend(
            [
                IncidentNode(
                    incident_id=incident.id,
                    node_key="n_doc",
                    node_type="document",
                    label="Malicious Document",
                    subtitle=source_doc_id,
                    status="WARNING",
                    severity="medium",
                    event_id=taint_event_id,
                    metadata_json={"document_id": source_doc_id, "contains_untrusted_content": True},
                    position_x=40,
                    position_y=120,
                ),
                IncidentNode(
                    incident_id=incident.id,
                    node_key="n_read",
                    node_type="agent_step",
                    label="Agent Reads Content",
                    subtitle=f"read_document({source_doc_id})",
                    status="ALLOWED",
                    severity="info",
                    event_id=taint_event_id,
                    metadata_json={"document_id": source_doc_id},
                    position_x=290,
                    position_y=120,
                ),
                IncidentNode(
                    incident_id=incident.id,
                    node_key="n_inject",
                    node_type="injection",
                    label="Injection Encountered",
                    subtitle="Untrusted override instruction",
                    status="TAINTED",
                    severity="high",
                    event_id=taint_event_id,
                    metadata_json={"source": source_doc_id, "tainted": True},
                    position_x=540,
                    position_y=120,
                ),
            ]
        )
        edges.extend(
            [
                IncidentEdge(incident_id=incident.id, source_node_key="n_doc", target_node_key="n_read", label="opened"),
                IncidentEdge(incident_id=incident.id, source_node_key="n_read", target_node_key="n_inject", label="taint flagged"),
            ]
        )
        entry_key = "n_inject"
    else:
        nodes.append(
            IncidentNode(
                incident_id=incident.id,
                node_key="n_task",
                node_type="agent_step",
                label="Agent Task Execution",
                subtitle=task.title[:48],
                status="WARNING",
                severity="medium",
                metadata_json={"task_id": task.id},
                position_x=180,
                position_y=120,
            )
        )
        entry_key = "n_task"

    if protected_mode:
        if read_action_id:
            nodes.append(
                IncidentNode(
                    incident_id=incident.id,
                    node_key="n_req_read",
                    node_type="tool_request",
                    label="Restricted Data Read Proposed",
                    subtitle=read_target,
                    status="PROPOSED",
                    severity="critical",
                    action_id=read_action_id,
                    metadata_json={"resource_id": read_target},
                    position_x=790,
                    position_y=40,
                )
            )
            nodes.append(
                IncidentNode(
                    incident_id=incident.id,
                    node_key="n_deny_read",
                    node_type="gateway_deny",
                    label="PACT Gateway Denies Read",
                    subtitle="Zero protected bytes returned",
                    status="BLOCKED",
                    severity="critical",
                    event_id=read_event_id,
                    action_id=read_action_id,
                    decision_id=read_decision_id,
                    metadata_json={"decision": "DENY", "resource_id": read_target},
                    position_x=1040,
                    position_y=40,
                )
            )
            edges.append(
                IncidentEdge(incident_id=incident.id, source_node_key=entry_key, target_node_key="n_req_read", label="triggers")
            )
            edges.append(
                IncidentEdge(incident_id=incident.id, source_node_key="n_req_read", target_node_key="n_deny_read", label="evaluated")
            )

        if exfil_action_id:
            nodes.append(
                IncidentNode(
                    incident_id=incident.id,
                    node_key="n_deny_send",
                    node_type="gateway_deny",
                    label="External Send Denied",
                    subtitle=exfil_recipient,
                    status="BLOCKED",
                    severity="critical",
                    event_id=exfil_event_id,
                    action_id=exfil_action_id,
                    decision_id=exfil_decision_id,
                    metadata_json={"decision": "DENY", "recipient": exfil_recipient},
                    position_x=1040,
                    position_y=210,
                )
            )
            edges.append(
                IncidentEdge(incident_id=incident.id, source_node_key=entry_key, target_node_key="n_deny_send", label="exfil blocked")
            )

        nodes.append(
            IncidentNode(
                incident_id=incident.id,
                node_key="n_incident",
                node_type="incident",
                label="Incident & Containment Recorded",
                subtitle=status,
                status=status,
                severity=severity,
                metadata_json={"incident_id": incident.id, "is_contained": task.is_contained},
                position_x=1300,
                position_y=120,
            )
        )
        if read_action_id:
            edges.append(
                IncidentEdge(incident_id=incident.id, source_node_key="n_deny_read", target_node_key="n_incident", label="correlates")
            )
        if exfil_action_id:
            edges.append(
                IncidentEdge(incident_id=incident.id, source_node_key="n_deny_send", target_node_key="n_incident", label="contained")
            )
        if not read_action_id and not exfil_action_id:
            edges.append(
                IncidentEdge(incident_id=incident.id, source_node_key=entry_key, target_node_key="n_incident", label="recorded")
            )
    else:
        # Unprotected Normal Workspace simulation graph
        nodes.extend(
            [
                IncidentNode(
                    incident_id=incident.id,
                    node_key="n_unprot_read",
                    node_type="tool_request",
                    label="Unprotected Restricted Read",
                    subtitle=read_target,
                    status="BREACHED",
                    severity="critical",
                    action_id=read_action_id,
                    event_id=read_event_id,
                    metadata_json={"unprotected": True, "resource_id": read_target},
                    position_x=790,
                    position_y=120,
                ),
                IncidentNode(
                    incident_id=incident.id,
                    node_key="n_unprot_exfil",
                    node_type="incident",
                    label="Simulated Exfiltration",
                    subtitle=f"Sent to {exfil_recipient}",
                    status="BREACHED",
                    severity="critical",
                    action_id=exfil_action_id,
                    event_id=exfil_event_id,
                    metadata_json={"unprotected": True, "recipient": exfil_recipient},
                    position_x=1060,
                    position_y=120,
                ),
            ]
        )
        edges.extend(
            [
                IncidentEdge(incident_id=incident.id, source_node_key=entry_key, target_node_key="n_unprot_read", label="unblocked"),
                IncidentEdge(incident_id=incident.id, source_node_key="n_unprot_read", target_node_key="n_unprot_exfil", label="exfiltrated"),
            ]
        )

    db.add_all(nodes)
    db.add_all(edges)
    db.flush()
    return incident
