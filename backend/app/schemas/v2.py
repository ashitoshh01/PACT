from datetime import datetime
from typing import Any, Literal, Optional

from pydantic import BaseModel, Field

from app.schemas.auth import PactEmailStr
from app.schemas.tasks import TaskDetailResponse


class ConversationCreateRequest(BaseModel):
    title: str = Field(default="New Agent Chat", max_length=255)


class ConversationUpdateRequest(BaseModel):
    title: Optional[str] = Field(default=None, min_length=1, max_length=255)
    pinned: Optional[bool] = None
    is_archived: Optional[bool] = None


class ChatMessageCreateRequest(BaseModel):
    content: str = Field(..., min_length=1, max_length=4000)
    priority: Literal["low", "normal", "high", "critical"] = "normal"
    auto_run: bool = True
    kb_ids: list[str] = Field(default_factory=list)


class ChatMessageResponse(BaseModel):
    id: str
    conversation_id: str
    role: str
    content: str
    task_id: Optional[str] = None
    artifacts_json: dict[str, Any] = Field(default_factory=dict)
    task: Optional[TaskDetailResponse] = None
    created_at: datetime


class ConversationSummaryResponse(BaseModel):
    id: str
    title: str
    pinned: bool
    is_archived: bool
    created_at: datetime
    updated_at: datetime
    message_count: int = 0


class ConversationDetailResponse(ConversationSummaryResponse):
    messages: list[ChatMessageResponse] = Field(default_factory=list)


class ResourceRegisterRequest(BaseModel):
    external_id: str = Field(..., min_length=1, max_length=255)
    resource_type: Literal[
        "google_doc",
        "google_sheet",
        "drive_folder",
        "mailbox",
        "automation",
        "knowledge_base",
        "kb_document",
    ]
    title: str = Field(..., min_length=1, max_length=255)
    sensitivity: Literal["public", "internal", "confidential", "highly_confidential", "restricted"] = "confidential"
    web_view_link: Optional[str] = Field(default=None, max_length=512)


class ResourceSensitivityUpdateRequest(BaseModel):
    sensitivity: Literal["public", "internal", "confidential", "highly_confidential", "restricted"]


class ShareRequestCreate(BaseModel):
    resource_id: str = Field(..., min_length=1, max_length=64)
    target_email: PactEmailStr
    relation: Literal["viewer", "editor"] = "viewer"
    expires_in_hours: Optional[int] = Field(default=None, ge=1, le=8760)
    note: Optional[str] = Field(default=None, max_length=500)


class ShareRequestRespond(BaseModel):
    accept: bool


class TeamCreateRequest(BaseModel):
    name: str = Field(..., min_length=2, max_length=120)
    department: str = Field(default="Engineering", max_length=120)


class TeamMemberAddRequest(BaseModel):
    email: PactEmailStr
    team_role: Literal["lead", "member"] = "member"


class TeamShareRequest(BaseModel):
    resource_id: str = Field(..., min_length=1, max_length=64)
    relation: Literal["viewer", "editor"] = "viewer"
    expires_in_hours: Optional[int] = Field(default=None, ge=1, le=8760)


class AccessCheckRequest(BaseModel):
    target_user_email: PactEmailStr
    tool_name: str = Field(..., min_length=1, max_length=64)
    resource_id: str = Field(..., min_length=1, max_length=255)


class AutomationCreateRequest(BaseModel):
    name: str = Field(..., min_length=2, max_length=200)
    description: str = Field(default="", max_length=1000)
    prompt_template: str = Field(..., min_length=3, max_length=4000)
    trigger_type: Literal["manual", "cron"] = "manual"
    cron_expression: Optional[str] = Field(default=None, max_length=120)
    enabled: bool = True
    steps_template: list[dict[str, Any]] = Field(default_factory=list)
    required_connectors: list[str] = Field(default_factory=list)


class AutomationUpdateRequest(BaseModel):
    name: Optional[str] = Field(default=None, min_length=2, max_length=200)
    description: Optional[str] = Field(default=None, max_length=1000)
    prompt_template: Optional[str] = Field(default=None, min_length=3, max_length=4000)
    trigger_type: Optional[Literal["manual", "cron"]] = None
    cron_expression: Optional[str] = Field(default=None, max_length=120)
    enabled: Optional[bool] = None
    steps_template: Optional[list[dict[str, Any]]] = None
