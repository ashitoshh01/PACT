from datetime import datetime
from typing import Any, Literal, Optional

from pydantic import BaseModel, Field


class TaskCreateRequest(BaseModel):
    title: str = Field(default="", max_length=255)
    description: str = Field(..., min_length=2, max_length=4000)
    scenario_type: str = Field(default="auto", max_length=64)
    priority: Literal["low", "normal", "high", "critical"] = "normal"
    conversation_id: Optional[str] = None
    auto_run: bool = True


class ApprovalRequest(BaseModel):
    approved: bool
    comment: Optional[str] = Field(default=None, max_length=500)


class ScopeAmendmentRequest(BaseModel):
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
    connector_name: str = "pact"
    arguments: dict[str, Any]
    input_bindings: dict[str, Any] = Field(default_factory=dict)
    output_json: dict[str, Any] = Field(default_factory=dict)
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
    arguments_hash: Optional[str] = None
    token_consumed_at: Optional[datetime] = None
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
    policy_version: str = "v2.0"
    arguments_hash: Optional[str] = None
    approval_expires_at: Optional[datetime] = None
    decision_receipt_json: dict[str, Any] = Field(default_factory=dict)
    approved_by: Optional[str]
    approved_at: Optional[datetime]
    created_at: datetime


class DataProvenanceResponse(BaseModel):
    id: str
    task_id: str
    step_id: Optional[str]
    source_type: str
    source_id: str
    trust_label: str
    classification: str
    parent_data_ids: list[str] = Field(default_factory=list)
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
    conversation_id: Optional[str] = None
    automation_id: Optional[str] = None
    title: str
    description: str
    scenario_type: str
    run_mode: str = "live_google"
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


class TaskDetailResponse(TaskSummaryResponse):
    task_scope: dict[str, Any]
    intent_contract_json: dict[str, Any] = Field(default_factory=dict)
    contract_amendments_json: list[dict[str, Any]] = Field(default_factory=list)
    steps: list[TaskStepResponse]
    actions: list[AgentActionResponse]
    decisions: list[SecurityDecisionResponse]
    provenance: list[DataProvenanceResponse] = Field(default_factory=list)
    events: list[EventResponse]
    incident: Optional[IncidentResponse]
