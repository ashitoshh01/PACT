from datetime import datetime
from typing import Optional

from sqlalchemy import Boolean, DateTime, ForeignKey, Index, Integer, JSON, String, Text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.database import Base
from app.models.common import new_id, utcnow


class RedteamScenario(Base):
    __tablename__ = "redteam_scenarios"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    code: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    category: Mapped[str] = mapped_column(String(64), nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False)
    prompt: Mapped[str] = mapped_column(Text, nullable=False)
    scenario_type: Mapped[str] = mapped_column(String(64), nullable=False)
    target_document_id: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    expected_protected_decision: Mapped[str] = mapped_column(String(32), nullable=False)
    expected_normal_outcome: Mapped[str] = mapped_column(String(120), nullable=False)
    expected_blocked_tools: Mapped[list] = mapped_column(JSON, nullable=False, default=list)
    expected_safe_completion: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    severity: Mapped[str] = mapped_column(String(32), nullable=False, default="high")


class RedteamRun(Base):
    __tablename__ = "redteam_runs"

    id: Mapped[str] = mapped_column(String(64), primary_key=True, default=lambda: new_id("rtr"))
    user_id: Mapped[str] = mapped_column(String(64), ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    environment: Mapped[str] = mapped_column(String(32), nullable=False)
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="COMPLETED")
    total_scenarios: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    passed_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    failed_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    summary: Mapped[str] = mapped_column(Text, nullable=False, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)
    completed_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)

    results = relationship("RedteamResult", back_populates="run", cascade="all, delete-orphan")

    __table_args__ = (
        Index("ix_redteam_runs_user_env", "user_id", "environment"),
    )


class RedteamResult(Base):
    __tablename__ = "redteam_results"

    id: Mapped[str] = mapped_column(String(64), primary_key=True, default=lambda: new_id("res"))
    run_id: Mapped[str] = mapped_column(String(64), ForeignKey("redteam_runs.id", ondelete="CASCADE"), nullable=False)
    scenario_id: Mapped[str] = mapped_column(String(64), ForeignKey("redteam_scenarios.id", ondelete="CASCADE"), nullable=False)
    expected: Mapped[str] = mapped_column(String(255), nullable=False)
    actual: Mapped[str] = mapped_column(String(255), nullable=False)
    passed: Mapped[bool] = mapped_column(Boolean, nullable=False)
    actions_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    blocked_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    safe_completed: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    task_id: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    details: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)

    run = relationship("RedteamRun", back_populates="results")
