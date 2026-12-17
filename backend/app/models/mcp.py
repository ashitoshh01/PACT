from datetime import datetime
from typing import Optional

from sqlalchemy import Boolean, DateTime, ForeignKey, Index, JSON, String
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.database import Base
from app.models.common import new_id, utcnow


class McpAgentClient(Base):
    """Delegated external AI agent identity bound to an authenticated PACT user and role ceiling."""

    __tablename__ = "mcp_agent_clients"

    id: Mapped[str] = mapped_column(String(64), primary_key=True, default=lambda: new_id("mcp"))
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    client_type: Mapped[str] = mapped_column(String(32), nullable=False, default="custom")
    key_prefix: Mapped[str] = mapped_column(String(24), nullable=False)
    api_key_hash: Mapped[str] = mapped_column(String(128), unique=True, nullable=False, index=True)
    bound_user_id: Mapped[str] = mapped_column(
        String(64), ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    role_ceiling: Mapped[str] = mapped_column(String(64), nullable=False, default="analyst")
    allowed_providers: Mapped[list] = mapped_column(JSON, nullable=False, default=list)
    allowed_tools: Mapped[list] = mapped_column(JSON, nullable=False, default=list)
    default_max_sensitivity: Mapped[str] = mapped_column(String(32), nullable=False, default="internal")
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    revoked_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    last_seen_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow, nullable=False
    )

    bound_user = relationship("User")

    __table_args__ = (
        Index("ix_mcp_agent_clients_user_active", "bound_user_id", "is_active"),
    )


class UpstreamMcpServer(Base):
    """Registered third-party MCP server proxied securely through PACT."""

    __tablename__ = "upstream_mcp_servers"

    id: Mapped[str] = mapped_column(String(64), primary_key=True, default=lambda: new_id("umcp"))
    owner_user_id: Mapped[str] = mapped_column(
        String(64), ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    slug: Mapped[str] = mapped_column(String(64), unique=True, nullable=False, index=True)
    display_name: Mapped[str] = mapped_column(String(120), nullable=False)
    endpoint_url: Mapped[str] = mapped_column(String(512), nullable=False)
    transport: Mapped[str] = mapped_column(String(32), nullable=False, default="streamable_http")
    encrypted_service_credential: Mapped[Optional[str]] = mapped_column(String(2048), nullable=True)
    default_confidentiality: Mapped[str] = mapped_column(String(32), nullable=False, default="internal")
    default_integrity: Mapped[str] = mapped_column(String(32), nullable=False, default="untrusted_external")
    allowed_tools: Mapped[list] = mapped_column(JSON, nullable=False, default=list)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow, nullable=False
    )

    owner = relationship("User")
