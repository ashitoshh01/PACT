from __future__ import annotations

from typing import TYPE_CHECKING, Any, Optional

from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.orm import Session

from app.connectors.base import BaseConnector, ConnectorManifest
from app.connectors.google.oauth_client import decrypt_token
from app.connectors.slack import adapter as slack_adapter
from app.models.oauth import OAuthConnection
from app.models.user import User
from app.security.contracts import ResourceMetadata
from app.security.rebac import register_resource, resolve_resource_record

if TYPE_CHECKING:
    from app.enterprise.tools_registry import ToolDefinition


class SlackListChannelsArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")
    limit: int = Field(default=50, ge=1, le=200)


class SlackReadThreadArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")
    channel_id: str = Field(..., min_length=1, max_length=128)
    thread_ts: str = Field(..., min_length=1, max_length=64)


class SlackSearchMessagesArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")
    query: str = Field(..., min_length=1, max_length=300)
    count: int = Field(default=20, ge=1, le=50)


class SlackPostMessageArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")
    channel_id: str = Field(..., min_length=1, max_length=128)
    text: str = Field(..., min_length=1, max_length=20000)
    thread_ts: Optional[str] = Field(default=None, max_length=64)


def _extract_slack_sentinel(sentinel_id: str):
    def _extractor(_db: Session, *, user: User, spec: "ToolDefinition", arguments: dict[str, Any], oauth_email: Optional[str]):
        return (
            ResourceMetadata("slack_channel", sentinel_id, True, sensitivity="internal", owner_user_id=user.id),
            sentinel_id,
        )

    return _extractor


def _extract_slack_channel(
    db: Session,
    *,
    user: User,
    spec: "ToolDefinition",
    arguments: dict[str, Any],
    oauth_email: Optional[str],
) -> tuple[ResourceMetadata, str]:
    channel_id = str(arguments.get("channel_id") or "").strip()
    res = resolve_resource_record(db, object_type="slack_channel", object_id=channel_id, user_id=user.id)
    if res is None:
        return (
            ResourceMetadata("slack_channel", channel_id or "missing", False, sensitivity="internal"),
            channel_id or "missing",
        )
    return (
        ResourceMetadata(
            resource_type=res.resource_type,
            resource_id=res.external_id,
            exists=True,
            sensitivity=res.sensitivity,
            contains_untrusted_content=bool(res.external_untrusted_source),
            owner_user_id=res.owner_user_id,
            extra={"title": res.title, "registry_id": res.id},
        ),
        res.external_id,
    )


class SlackConnector(BaseConnector):
    """Slack workspace connector for channels, threads, search, and outbound messaging."""

    manifest = ConnectorManifest(
        provider_id="slack",
        display_name="Slack Workspace",
        description="Read Slack channels/threads and post messages through PACT policy & DLP controls.",
        auth_type="oauth2",
        required_scopes=("channels:read", "chat:write"),
        capabilities=("read", "write", "egress", "sync"),
        resource_types=("slack_channel",),
    )

    def is_configured(self) -> bool:
        return True

    def get_connection_status(self, db: Session, *, user_id: str) -> dict[str, Any]:
        conn = (
            db.query(OAuthConnection)
            .filter(OAuthConnection.user_id == user_id, OAuthConnection.provider == "slack")
            .first()
        )
        return {
            "provider_id": "slack",
            "display_name": self.manifest.display_name,
            "configured": self.is_configured(),
            "connected": bool(conn and conn.status == "CONNECTED"),
            "status": conn.status if conn else "DISCONNECTED",
            "provider_email": conn.provider_email if conn else None,
            "granted_scopes": list(conn.granted_scopes or []) if conn else [],
            "updated_at": conn.updated_at.isoformat() if conn else None,
        }

    def check_credentials_and_scopes(
        self, conn: Optional[OAuthConnection], required_scopes: list[str]
    ) -> tuple[bool, list[str]]:
        if conn is None or conn.status != "CONNECTED":
            return False, required_scopes
        granted = set(conn.granted_scopes or [])
        missing = [s for s in required_scopes if s not in granted]
        return len(missing) == 0, missing

    def _resolve_token_sync(self, db: Session, *, user_id: str, required_scopes: list[str]) -> tuple[str, str]:
        conn = (
            db.query(OAuthConnection)
            .filter(
                OAuthConnection.user_id == user_id,
                OAuthConnection.provider == "slack",
                OAuthConnection.status == "CONNECTED",
            )
            .first()
        )
        ok, missing = self.check_credentials_and_scopes(conn, required_scopes)
        if not ok or conn is None:
            raise ValueError(f"Slack is not connected or missing scopes: {', '.join(missing)}")
        tok = decrypt_token(conn.encrypted_access_token)
        if not tok:
            raise ValueError("Slack access token missing.")
        return tok, conn.provider_email

    async def resolve_access_token_async(
        self, db: Session, *, user_id: str, required_scopes: list[str]
    ) -> tuple[str, str]:
        return self._resolve_token_sync(db, user_id=user_id, required_scopes=required_scopes)

    def resolve_access_token_sync(
        self, db: Session, *, user_id: str, required_scopes: list[str]
    ) -> tuple[str, str]:
        return self._resolve_token_sync(db, user_id=user_id, required_scopes=required_scopes)

    def get_sync_tool_spec(self) -> dict[str, Any]:
        return {
            "tool_name": "slack.list_channels",
            "operation": "read",
            "resource_type": "slack_channel",
            "resource_id": "SLACK_ROOT",
            "arguments": {"limit": 50},
            "task_title": "Slack Channel Sync",
            "task_prompt": "List and sync Slack channels into PACT resource registry.",
        }

    def register_synced_resources(
        self, db: Session, *, user_id: str, listing: dict[str, Any]
    ) -> list[dict[str, Any]]:
        synced: list[dict[str, Any]] = []
        for ch in listing.get("channels", []):
            is_ext = bool(ch.get("is_ext_shared"))
            reg = register_resource(
                db,
                owner_user_id=user_id,
                external_id=str(ch["channel_id"]),
                resource_type="slack_channel",
                title=f"#{ch.get('name', ch['channel_id'])}",
                sensitivity="confidential" if ch.get("is_private") else "internal",
                external_untrusted_source=is_ext,
                metadata_json={"is_private": bool(ch.get("is_private")), "is_ext_shared": is_ext},
            )
            synced.append(
                {
                    "id": reg.id,
                    "external_id": reg.external_id,
                    "title": reg.title,
                    "resource_type": reg.resource_type,
                }
            )
        return synced

    def get_tools(self) -> list["ToolDefinition"]:
        from app.enterprise.tools_registry import ToolDefinition

        sentinels = ("SLACK_ROOT", "SLACK_SEARCH")
        return [
            ToolDefinition(
                name="slack.list_channels",
                connector_name="slack",
                provider_id="slack",
                description="List Slack channels visible to the connected workspace.",
                args_schema=SlackListChannelsArgs,
                operation="read",
                resource_type="slack_channel",
                base_sensitivity="internal",
                is_write=False,
                is_sensitive_capability=False,
                requires_approval_by_default=False,
                required_scopes=("channels:read",),
                rebac_managed=True,
                rebac_sentinel_ids=sentinels,
                resource_extractor=_extract_slack_sentinel("SLACK_ROOT"),
                async_adapter=lambda tok, a: slack_adapter.list_channels_async(tok, limit=a.limit),
                sync_adapter=lambda tok, a: slack_adapter.list_channels_sync(tok, limit=a.limit),
            ),
            ToolDefinition(
                name="slack.read_thread",
                connector_name="slack",
                provider_id="slack",
                description="Read messages from an authorized Slack channel thread.",
                args_schema=SlackReadThreadArgs,
                operation="read",
                resource_type="slack_channel",
                base_sensitivity="internal",
                is_write=False,
                is_sensitive_capability=True,
                requires_approval_by_default=False,
                required_scopes=("channels:read",),
                rebac_managed=True,
                rebac_sentinel_ids=sentinels,
                resource_extractor=_extract_slack_channel,
                async_adapter=lambda tok, a: slack_adapter.read_thread_async(
                    tok, channel_id=a.channel_id, thread_ts=a.thread_ts
                ),
                sync_adapter=lambda tok, a: slack_adapter.read_thread_sync(
                    tok, channel_id=a.channel_id, thread_ts=a.thread_ts
                ),
            ),
            ToolDefinition(
                name="slack.search_messages",
                connector_name="slack",
                provider_id="slack",
                description="Search Slack messages by query.",
                args_schema=SlackSearchMessagesArgs,
                operation="read",
                resource_type="slack_channel",
                base_sensitivity="internal",
                is_write=False,
                is_sensitive_capability=True,
                requires_approval_by_default=False,
                required_scopes=("channels:read",),
                rebac_managed=True,
                rebac_sentinel_ids=sentinels,
                resource_extractor=_extract_slack_sentinel("SLACK_SEARCH"),
                async_adapter=lambda tok, a: slack_adapter.search_messages_async(tok, query=a.query, count=a.count),
                sync_adapter=lambda tok, a: slack_adapter.search_messages_sync(tok, query=a.query, count=a.count),
            ),
            ToolDefinition(
                name="slack.post_message",
                connector_name="slack",
                provider_id="slack",
                description="Post a message to a Slack channel (subject to DLP and destination controls).",
                args_schema=SlackPostMessageArgs,
                operation="egress",
                resource_type="slack_channel",
                base_sensitivity="internal",
                is_write=True,
                is_sensitive_capability=True,
                requires_approval_by_default=False,
                required_scopes=("chat:write",),
                rebac_managed=True,
                rebac_sentinel_ids=sentinels,
                resource_extractor=_extract_slack_channel,
                async_adapter=lambda tok, a: slack_adapter.post_message_async(
                    tok, channel_id=a.channel_id, text=a.text, thread_ts=a.thread_ts
                ),
                sync_adapter=lambda tok, a: slack_adapter.post_message_sync(
                    tok, channel_id=a.channel_id, text=a.text, thread_ts=a.thread_ts
                ),
            ),
        ]
