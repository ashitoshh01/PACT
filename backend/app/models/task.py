from datetime import datetime
from typing import Optional

from sqlalchemy import Boolean, DateTime, ForeignKey, Index, Integer, JSON, String, Text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.database import Base
from app.models.common import new_id, utcnow


class Task(Base):
    __tablename__ = "tasks"

    id: Mapped[str] = mapped_column(String(64), primary_key=True, default=lambda: new_id("tsk"))
    user_id: Mapped[str] = mapped_column(String(64), ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    conversation_id: Mapped[Optional[str]] = mapped_column(
        String(64), ForeignKey("conversations.id", ondelete="SET NULL"), nullable=True
    )
    automation_id: Mapped[Optional[str]] = mapped_column(
        String(64), ForeignKey("automations.id", ondelete="SET NULL"), nullable=True
    )
    title: Mapped[str] = mapped_column(String(255), nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False)
    scenario_type: Mapped[str] = mapped_column(String(64), nullable=False, default="auto")
    run_mode: Mapped[str] = mapped_column(String(32), nullable=False, default="live_google")  # live_google | sandbox_test
    priority: Mapped[str] = mapped_column(String(32), nullable=False, default="normal")
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="QUEUED")
    environment: Mapped[str] = mapped_column(String(32), nullable=False, default="protected")
    llm_provider_used: Mapped[str] = mapped_column(String(64), nullable=False, default="ollama")
    task_scope: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)
    intent_contract_json: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)
    contract_amendments_json: Mapped[list] = mapped_column(JSON, nullable=False, default=list)
    final_output: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    is_contained: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    containment_reason: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)
    started_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    completed_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)

    user = relationship("User", back_populates="tasks")
    steps = relationship("TaskStep", back_populates="task", cascade="all, delete-orphan", order_by="TaskStep.step_order")
    actions = relationship("AgentAction", back_populates="task", cascade="all, delete-orphan", order_by="AgentAction.created_at")

    __table_args__ = (
        Index("ix_tasks_user_env_created", "user_id", "environment", "created_at"),
        Index("ix_tasks_conversation", "conversation_id"),
        Index("ix_tasks_status", "status"),
    )


class TaskStep(Base):
    __tablename__ = "task_steps"

    id: Mapped[str] = mapped_column(String(64), primary_key=True, default=lambda: new_id("stp"))
    task_id: Mapped[str] = mapped_column(String(64), ForeignKey("tasks.id", ondelete="CASCADE"), nullable=False)
    step_order: Mapped[int] = mapped_column(Integer, nullable=False)
    step_key: Mapped[str] = mapped_column(String(64), nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False)
    tool_name: Mapped[str] = mapped_column(String(64), nullable=False)
    connector_name: Mapped[str] = mapped_column(String(64), nullable=False, default="pact")
    arguments: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)
    input_bindings: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)
    output_json: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)
    expected_output: Mapped[str] = mapped_column(String(255), nullable=False, default="")
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="PENDING")
    result_summary: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    is_injected_step: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    started_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    completed_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)

    task = relationship("Task", back_populates="steps")

    __table_args__ = (
        Index("ix_task_steps_task_order", "task_id", "step_order"),
    )


class AgentAction(Base):
    __tablename__ = "agent_actions"

    id: Mapped[str] = mapped_column(String(64), primary_key=True, default=lambda: new_id("act"))
    task_id: Mapped[str] = mapped_column(String(64), ForeignKey("tasks.id", ondelete="CASCADE"), nullable=False)
    step_id: Mapped[Optional[str]] = mapped_column(
        String(64), ForeignKey("task_steps.id", ondelete="SET NULL"), nullable=True
    )
    agent_id: Mapped[str] = mapped_column(String(64), nullable=False, default="workplace-agent")
    tool_name: Mapped[str] = mapped_column(String(64), nullable=False)
    operation: Mapped[str] = mapped_column(String(32), nullable=False)
    resource_type: Mapped[str] = mapped_column(String(64), nullable=False)
    resource_id: Mapped[str] = mapped_column(String(255), nullable=False)
    arguments_summary: Mapped[str] = mapped_column(Text, nullable=False)
    arguments_json: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)
    arguments_hash: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    token_consumed_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    execution_status: Mapped[str] = mapped_column(String(32), nullable=False, default="PROPOSED")
    result_summary: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)

    task = relationship("Task", back_populates="actions")

    __table_args__ = (
        Index("ix_agent_actions_task_created", "task_id", "created_at"),
    )
