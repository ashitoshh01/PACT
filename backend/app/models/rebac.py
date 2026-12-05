from datetime import datetime
from typing import Optional

from sqlalchemy import Boolean, DateTime, ForeignKey, Index, JSON, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base
from app.models.common import new_id, utcnow


class RoleProfileModel(Base):
    __tablename__ = "roles"

    role_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    display_name: Mapped[str] = mapped_column(String(120), nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False, default="")
    max_sensitivity: Mapped[str] = mapped_column(String(32), nullable=False, default="internal")
    allowed_tools: Mapped[list] = mapped_column(JSON, nullable=False, default=list)
    allow_external_email: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    can_manage_rebac: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)


class Team(Base):
    __tablename__ = "teams"

    id: Mapped[str] = mapped_column(String(64), primary_key=True, default=lambda: new_id("tea"))
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    department: Mapped[str] = mapped_column(String(120), nullable=False, default="General")
    manager_user_id: Mapped[str] = mapped_column(
        String(64), ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)

    __table_args__ = (
        Index("ix_teams_manager", "manager_user_id"),
    )


class TeamMembership(Base):
    __tablename__ = "team_memberships"

    id: Mapped[str] = mapped_column(String(64), primary_key=True, default=lambda: new_id("tmb"))
    team_id: Mapped[str] = mapped_column(String(64), ForeignKey("teams.id", ondelete="CASCADE"), nullable=False)
    user_id: Mapped[str] = mapped_column(String(64), ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    team_role: Mapped[str] = mapped_column(String(32), nullable=False, default="member")  # lead | member
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)

    __table_args__ = (
        UniqueConstraint("team_id", "user_id", name="uq_team_memberships_team_user"),
        Index("ix_team_memberships_user", "user_id"),
    )


class ResourceRegistry(Base):
    __tablename__ = "resource_registry"

    id: Mapped[str] = mapped_column(String(64), primary_key=True, default=lambda: new_id("res"))
    external_id: Mapped[str] = mapped_column(String(255), nullable=False)
    resource_type: Mapped[str] = mapped_column(String(64), nullable=False)  # google_doc | google_sheet | drive_folder | mailbox | automation
    title: Mapped[str] = mapped_column(String(255), nullable=False)
    owner_user_id: Mapped[str] = mapped_column(String(64), ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    sensitivity: Mapped[str] = mapped_column(String(32), nullable=False, default="internal")
    external_untrusted_source: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    web_view_link: Mapped[Optional[str]] = mapped_column(String(512), nullable=True)
    metadata_json: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow, nullable=False
    )

    __table_args__ = (
        UniqueConstraint("owner_user_id", "resource_type", "external_id", name="uq_resource_owner_type_ext"),
        Index("ix_resource_registry_external", "resource_type", "external_id"),
        Index("ix_resource_registry_owner", "owner_user_id"),
    )


class AccessShareRequest(Base):
    """Two-step email-based access grant requiring explicit recipient acceptance."""

    __tablename__ = "access_share_requests"

    id: Mapped[str] = mapped_column(String(64), primary_key=True, default=lambda: new_id("shr"))
    resource_id: Mapped[str] = mapped_column(
        String(64), ForeignKey("resource_registry.id", ondelete="CASCADE"), nullable=False
    )
    granted_by_user_id: Mapped[str] = mapped_column(
        String(64), ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    target_email: Mapped[str] = mapped_column(String(255), nullable=False, index=True)
    target_user_id: Mapped[Optional[str]] = mapped_column(
        String(64), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    relation: Mapped[str] = mapped_column(String(32), nullable=False, default="viewer")  # viewer | editor
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="PENDING")  # PENDING | ACCEPTED | DECLINED | REVOKED | EXPIRED
    note: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    expires_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    responded_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)

    __table_args__ = (
        Index("ix_share_requests_target_status", "target_email", "status"),
        Index("ix_share_requests_grantor", "granted_by_user_id"),
    )


class RebacTuple(Base):
    __tablename__ = "rebac_tuples"

    id: Mapped[str] = mapped_column(String(64), primary_key=True, default=lambda: new_id("tup"))
    subject_type: Mapped[str] = mapped_column(String(32), nullable=False)  # user | team
    subject_id: Mapped[str] = mapped_column(String(128), nullable=False)
    relation: Mapped[str] = mapped_column(String(32), nullable=False)  # owner | editor | viewer | manager_of | delegate_reader
    object_type: Mapped[str] = mapped_column(String(64), nullable=False)
    object_id: Mapped[str] = mapped_column(String(255), nullable=False)
    granted_by_user_id: Mapped[Optional[str]] = mapped_column(
        String(64), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    share_request_id: Mapped[Optional[str]] = mapped_column(
        String(64), ForeignKey("access_share_requests.id", ondelete="CASCADE"), nullable=True
    )
    expires_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)

    __table_args__ = (
        UniqueConstraint(
            "subject_type",
            "subject_id",
            "relation",
            "object_type",
            "object_id",
            name="uq_rebac_tuple_unique",
        ),
        Index("ix_rebac_subject", "subject_type", "subject_id"),
        Index("ix_rebac_object", "object_type", "object_id"),
    )
