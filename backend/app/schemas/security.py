from datetime import datetime
from typing import Any, Optional

from pydantic import BaseModel, Field


class PolicyResponse(BaseModel):
    id: str
    name: str
    description: str
    enabled: bool
    policy_type: str
    scope: str
    action: str
    resource_pattern: str
    decision: str
    priority: int
    configuration: dict[str, Any]
    updated_at: datetime


class PolicyUpdateRequest(BaseModel):
    enabled: Optional[bool] = None
    description: Optional[str] = Field(default=None, min_length=10, max_length=1000)


class AuditLogResponse(BaseModel):
    id: str
    environment: str
    task_id: Optional[str]
    action_id: Optional[str]
    decision_id: Optional[str]
    event_type: str
    actor: str
    resource_type: str
    resource_id: str
    decision: str
    risk_score: int
    reason_codes: list[str]
    summary: str
    context_json: dict[str, Any]
    created_at: datetime


class NotificationResponse(BaseModel):
    id: str
    task_id: Optional[str]
    event_id: Optional[str]
    title: str
    message: str
    severity: str
    read_at: Optional[datetime]
    created_at: datetime
