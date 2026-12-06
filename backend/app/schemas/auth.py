from datetime import datetime
import re
from typing import Annotated, Literal, Optional

from pydantic import AfterValidator, BaseModel, ConfigDict, Field


_EMAIL_RE = re.compile(r"^[A-Za-z0-9.!#$%&'*+/=?^_`{|}~-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+$")
ValidRole = Literal["manager", "developer", "finance_analyst", "hr_manager", "security_admin"]


def _validate_pact_email(value: str) -> str:
    norm = value.strip().lower()
    if not _EMAIL_RE.match(norm):
        raise ValueError("Invalid email address format")
    return norm


PactEmailStr = Annotated[str, AfterValidator(_validate_pact_email)]


class RegisterRequest(BaseModel):
    model_config = ConfigDict(extra="ignore")

    email: PactEmailStr
    password: str = Field(..., min_length=8, max_length=128)
    display_name: str = Field(..., min_length=2, max_length=120)
    role: ValidRole = "developer"


class LoginRequest(BaseModel):
    email: PactEmailStr
    password: str = Field(..., min_length=1, max_length=128)


class RoleOnboardingRequest(BaseModel):
    role: ValidRole


class RolePromotionRequest(BaseModel):
    role: ValidRole


class UserResponse(BaseModel):
    id: str
    email: str
    display_name: str
    role: str
    role_confirmed: bool = True
    auth_provider: str = "local"
    avatar_url: Optional[str] = None
    environment: Literal["protected"] = "protected"
    environment_label: str = "PACT Protected Workspace"
    protection_enabled: bool = True
    created_at: datetime


class AuthResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"
    user: UserResponse
    llm_status: Optional[dict] = None
