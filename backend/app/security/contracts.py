from dataclasses import dataclass, field
import hashlib
import hmac
import secrets
from typing import Any, Literal, Optional


DecisionValue = Literal["ALLOW", "DENY", "REQUIRE_APPROVAL"]


class SecurityBypassError(PermissionError):
    """Raised when code attempts to execute a protected tool without gateway authorization."""


class ContainmentActiveError(PermissionError):
    """Raised when a sensitive action is attempted on a contained task/session."""


_GATEWAY_MINT_KEY = secrets.token_bytes(32)


@dataclass(frozen=True)
class AuthorizedExecutionToken:
    """Non-forgeable capability token minted solely by PactGateway on ALLOW."""

    action_id: str
    decision_id: str
    tool_name: str
    resource_id: str
    environment: str
    signature: str

    @classmethod
    def mint(
        cls,
        *,
        action_id: str,
        decision_id: str,
        tool_name: str,
        resource_id: str,
        environment: str,
    ) -> "AuthorizedExecutionToken":
        payload = f"{action_id}|{decision_id}|{tool_name}|{resource_id}|{environment}".encode("utf-8")
        sig = hmac.new(_GATEWAY_MINT_KEY, payload, hashlib.sha256).hexdigest()
        return cls(
            action_id=action_id,
            decision_id=decision_id,
            tool_name=tool_name,
            resource_id=resource_id,
            environment=environment,
            signature=sig,
        )

    def verify(self, *, action_id: str, tool_name: str, resource_id: str, environment: str) -> bool:
        if environment != "protected":
            return False
        payload = f"{self.action_id}|{self.decision_id}|{self.tool_name}|{self.resource_id}|{self.environment}".encode(
            "utf-8"
        )
        expected = hmac.new(_GATEWAY_MINT_KEY, payload, hashlib.sha256).hexdigest()
        if not hmac.compare_digest(self.signature, expected):
            return False
        return (
            self.action_id == action_id
            and self.tool_name == tool_name
            and self.resource_id == resource_id
            and self.environment == environment
        )


@dataclass
class ResourceMetadata:
    resource_type: str
    resource_id: str
    exists: bool
    sensitivity: str = "internal"
    allowed_roles: list[str] = field(default_factory=list)
    contains_untrusted_content: bool = False
    extra: dict[str, Any] = field(default_factory=dict)


@dataclass
class RiskFactor:
    factor: str
    weight: int
    description: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {"factor": self.factor, "weight": self.weight, "description": self.description}


@dataclass
class ActionRequest:
    action_id: str
    task_id: str
    step_id: Optional[str]
    agent_id: str
    principal_id: str
    principal_role: str
    environment: str
    tool_name: str
    operation: str
    arguments: dict[str, Any]
    task_scope: dict[str, Any] = field(default_factory=dict)
    task_tainted: bool = False
    is_contained: bool = False
    is_injected_step: bool = False
    source_document_id: Optional[str] = None


@dataclass
class GatewayEvaluation:
    decision: DecisionValue
    risk_score: int
    risk_factors: list[RiskFactor]
    reason_codes: list[str]
    explanation: str
    policy_ids: list[str]
    should_contain: bool = False
    containment_reason: Optional[str] = None
    resource_type: str = "unknown"
    resource_id: str = "unknown"
