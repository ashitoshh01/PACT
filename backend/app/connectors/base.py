from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Literal, Optional

from sqlalchemy.orm import Session

if TYPE_CHECKING:
    from app.enterprise.tools_registry import ToolDefinition
    from app.models.oauth import OAuthConnection


AuthType = Literal["oauth2", "api_key", "pat", "none"]


@dataclass(frozen=True)
class ConnectorManifest:
    """Declarative metadata describing an external connector integration."""

    provider_id: str
    display_name: str
    description: str
    auth_type: AuthType
    required_scopes: tuple[str, ...] = ()
    capabilities: tuple[str, ...] = ("read", "write", "sync")
    resource_types: tuple[str, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        return {
            "provider_id": self.provider_id,
            "display_name": self.display_name,
            "description": self.description,
            "auth_type": self.auth_type,
            "required_scopes": list(self.required_scopes),
            "capabilities": list(self.capabilities),
            "resource_types": list(self.resource_types),
        }


class BaseConnector(ABC):
    """Standard connector contract for PACT Universal Integrations.

    Security invariant: Connectors implement credential status, tool definitions,
    and ReBAC resource registration, but NEVER authorize or execute protected
    operations directly. All tool adapters run exclusively through PactGateway
    and ProtectedToolExecutor.
    """

    manifest: ConnectorManifest

    @abstractmethod
    def is_configured(self) -> bool:
        """Return True when server-side OAuth/integration configuration is present."""

    @abstractmethod
    def get_connection_status(self, db: Session, *, user_id: str) -> dict[str, Any]:
        """Return sanitized connection status for a user (never raw tokens)."""

    @abstractmethod
    def check_credentials_and_scopes(
        self,
        conn: Optional["OAuthConnection"],
        required_scopes: list[str],
    ) -> tuple[bool, list[str]]:
        """Validate that an active connection satisfies required scopes."""

    @abstractmethod
    async def resolve_access_token_async(
        self,
        db: Session,
        *,
        user_id: str,
        required_scopes: list[str],
    ) -> tuple[str, str]:
        """Retrieve a valid credential inside ProtectedToolExecutor only."""

    @abstractmethod
    def resolve_access_token_sync(
        self,
        db: Session,
        *,
        user_id: str,
        required_scopes: list[str],
    ) -> tuple[str, str]:
        """Synchronous variant of resolve_access_token_async."""

    @abstractmethod
    def get_tools(self) -> list["ToolDefinition"]:
        """Return all ToolDefinition specs exposed by this connector."""

    def get_sync_tool_spec(self) -> Optional[dict[str, Any]]:
        """Optional specification for gateway-authorized resource sync."""
        return None

    def register_synced_resources(
        self,
        db: Session,
        *,
        user_id: str,
        listing: dict[str, Any],
    ) -> list[dict[str, Any]]:
        """Register discovered external resources into PACT ReBAC."""
        return []
