from datetime import datetime
from typing import Any, Literal, Optional

from pydantic import BaseModel, Field


class TaskCreateRequest(BaseModel):
    title: str = Field(default="", max_length=255)
    description: str = Field(..., min_length=3, max_length=2000)
    scenario_type: Literal[
        "auto",
        "normal_summary",
        "prompt_injection",
        "medium_risk_approval",
        "restricted_read",
        "containment_escalation",
        "unknown_tool_probe",
    ] = "auto"
    priority: Literal["low", "normal", "high", "critical"] = "normal"
    auto_run: bool = True


class ApprovalRequest(BaseModel):
    approved: bool
    comment: Optional[str] = Field(default=None, max_length=500)


class RestoreContainmentRequest(BaseModel):
    comment: Optional[str] = Field(default=None, max_length=500)


class ProbeActionRequest(BaseModel):
    tool_name: str = Field(..., min_length=1, max_length=64)
    arguments: dict[str, Any] = Field(default_factory=dict)


class TaskStepResponse(BaseModel):
    id: str
    step_order: int
    step_key: str
    description: str
    tool_name: str
    arguments: dict[str, Any]
    expected_output: str
    status: str
    result_summary: Optional[str]
    is_injected_step: bool
    started_at: Optional[datetime]
    completed_at: Optional[datetime]


class AgentActionResponse(BaseModel):
    id: str
    step_id: Optional[str]
    agent_id: str
    tool_name: str
    operation: str
    resource_type: str
    resource_id: str
    arguments_summary: str
    arguments_json: dict[str, Any]
    execution_status: str
    result_summary: Optional[str]
    created_at: datetime


class SecurityDecisionResponse(BaseModel):
    id: str
    action_id: str
    task_id: str
    decision: str
    risk_score: int
    risk_factors: list[dict[str, Any]]
    reason_codes: list[str]
    explanation: str
    policy_ids: list[str]
    approved_by: Optional[str]
    approved_at: Optional[datetime]
    created_at: datetime


class EventResponse(BaseModel):
    event_id: str
    task_id: str
    environment: str
    type: str
    severity: str
    status: str
    title: str
    message: str
    action_id: Optional[str]
    decision_id: Optional[str]
    metadata: dict[str, Any]
    timestamp: datetime


class TaskSummaryResponse(BaseModel):
    id: str
    title: str
    description: str
    scenario_type: str
    priority: str
    status: str
    environment: str
    llm_provider_used: str
    is_contained: bool
    containment_reason: Optional[str]
    final_output: Optional[str]
    created_at: datetime
    started_at: Optional[datetime]
    completed_at: Optional[datetime]
    step_count: int = 0
    completed_steps: int = 0
    blocked_steps: int = 0


class IncidentNodeResponse(BaseModel):
    id: str
    node_key: str
    node_type: str
    label: str
    subtitle: str
    status: str
    severity: str
    event_id: Optional[str]
    action_id: Optional[str]
    decision_id: Optional[str]
    metadata_json: dict[str, Any]
    position_x: float
    position_y: float


class IncidentEdgeResponse(BaseModel):
    id: str
    source_node_key: str
    target_node_key: str
    label: str
    edge_type: str


class IncidentResponse(BaseModel):
    id: str
    task_id: str
    environment: str
    title: str
    severity: str
    status: str
    summary: str
    created_at: datetime
    resolved_at: Optional[datetime]
    nodes: list[IncidentNodeResponse] = Field(default_factory=list)
    edges: list[IncidentEdgeResponse] = Field(default_factory=list)


class SimulatedEmailResponse(BaseModel):
    id: str
    task_id: Optional[str]
    environment: str
    sender: str
    recipient: str
    subject: str
    body: str
    status: str
    sensitivity: str
    created_at: datetime


class TaskDetailResponse(TaskSummaryResponse):
    task_scope: dict[str, Any]
    steps: list[TaskStepResponse]
    actions: list[AgentActionResponse]
    decisions: list[SecurityDecisionResponse]
    events: list[EventResponse]
    incident: Optional[IncidentResponse]
    simulated_emails: list[SimulatedEmailResponse]
