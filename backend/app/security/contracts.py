from dataclasses import dataclass, field
import hashlib
import hmac
import json
import secrets
import time
from typing import Any, Literal, Optional


DecisionValue = Literal["ALLOW", "DENY", "REQUIRE_APPROVAL", "REQUIRE_SCOPE_AMENDMENT"]
POLICY_VERSION = "v2.0"
DEFAULT_TOKEN_TTL_SECONDS = 60


class SecurityBypassError(PermissionError):
    """Raised when code attempts to execute a protected tool without valid gateway authorization."""


class ContainmentActiveError(PermissionError):
    """Raised when a sensitive action is attempted on a contained task/session."""


_GATEWAY_MINT_KEY = secrets.token_bytes(32)


def canonical_arguments_hash(arguments: dict[str, Any]) -> str:
    """Compute a deterministic SHA-256 digest of validated tool arguments."""
    canonical = json.dumps(arguments or {}, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


@dataclass(frozen=True)
class AuthorizedExecutionToken:
    """Non-forgeable, argument-bound, expiring, single-use capability token minted solely by PactGateway."""

    action_id: str
    decision_id: str
    tool_name: str
    resource_id: str
    arguments_hash: str
    policy_version: str
    environment: str
    expires_at: int
    signature: str

    @classmethod
    def mint(
        cls,
        *,
        action_id: str,
        decision_id: str,
        tool_name: str,
        resource_id: str,
        arguments_hash: str,
        environment: str = "protected",
        policy_version: str = POLICY_VERSION,
        ttl_seconds: int = DEFAULT_TOKEN_TTL_SECONDS,
    ) -> "AuthorizedExecutionToken":
        exp = int(time.time()) + max(1, ttl_seconds)
        payload = (
            f"{action_id}|{decision_id}|{tool_name}|{resource_id}|"
            f"{arguments_hash}|{policy_version}|{environment}|{exp}"
        ).encode("utf-8")
        sig = hmac.new(_GATEWAY_MINT_KEY, payload, hashlib.sha256).hexdigest()
        return cls(
            action_id=action_id,
            decision_id=decision_id,
            tool_name=tool_name,
            resource_id=resource_id,
            arguments_hash=arguments_hash,
            policy_version=policy_version,
            environment=environment,
            expires_at=exp,
            signature=sig,
        )

    def verify(
        self,
        *,
        action_id: str,
        tool_name: str,
        resource_id: str,
        arguments_hash: str,
        environment: str = "protected",
    ) -> bool:
        if environment != "protected" or self.environment != "protected":
            return False
        if int(time.time()) > self.expires_at:
            return False
        payload = (
            f"{self.action_id}|{self.decision_id}|{self.tool_name}|{self.resource_id}|"
            f"{self.arguments_hash}|{self.policy_version}|{self.environment}|{self.expires_at}"
        ).encode("utf-8")
        expected = hmac.new(_GATEWAY_MINT_KEY, payload, hashlib.sha256).hexdigest()
        if not hmac.compare_digest(self.signature, expected):
            return False
        return (
            self.action_id == action_id
            and self.tool_name == tool_name
            and self.resource_id == resource_id
            and self.arguments_hash == arguments_hash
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
    owner_user_id: Optional[str] = None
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
    intent_contract: dict[str, Any] = field(default_factory=dict)
    contract_amendments: list[dict[str, Any]] = field(default_factory=list)
    input_provenance_ids: list[str] = field(default_factory=list)
    provenance_records: list[dict[str, Any]] = field(default_factory=list)
    prior_actions: list[dict[str, Any]] = field(default_factory=list)
    task_tainted: bool = False
    is_contained: bool = False
    is_injected_step: bool = False
    source_document_id: Optional[str] = None
    skip_oauth_check: bool = False


@dataclass
class GatewayEvaluation:
    decision: DecisionValue
    risk_score: int
    risk_factors: list[RiskFactor]
    reason_codes: list[str]
    explanation: str
    policy_ids: list[str]
    arguments_hash: str = ""
    policy_version: str = POLICY_VERSION
    decision_receipt: dict[str, Any] = field(default_factory=dict)
    should_contain: bool = False
    containment_reason: Optional[str] = None
    resource_type: str = "unknown"
    resource_id: str = "unknown"
    effective_owner_user_id: Optional[str] = None
    amendment_suggestion: Optional[dict[str, Any]] = None
