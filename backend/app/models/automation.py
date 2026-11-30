"""n8n workflows, executions, event subscriptions, schedules, approvals."""
import uuid
from datetime import datetime
from typing import Optional

from sqlalchemy import Boolean, DateTime, ForeignKey, Integer, String, Text
from sqlalchemy.dialects.postgresql import ARRAY, JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base, Timestamps, UUIDPk


class Workflow(UUIDPk, Timestamps, Base):
    __tablename__ = "workflows"
    n8n_workflow_id: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    key: Mapped[Optional[str]] = mapped_column(String(80), unique=True)  # stable key for Nexus pack workflows
    name: Mapped[str] = mapped_column(String(300))
    description: Mapped[str] = mapped_column(Text, default="")
    active: Mapped[bool] = mapped_column(Boolean, default=False)
    tags: Mapped[list[str]] = mapped_column(ARRAY(String(80)), default=list)
    trigger_types: Mapped[list[str]] = mapped_column(ARRAY(String(60)), default=list)
    webhook_path: Mapped[Optional[str]] = mapped_column(String(300))
    webhook_method: Mapped[Optional[str]] = mapped_column(String(10))
    risk_level: Mapped[str] = mapped_column(String(20), default="low")  # low|medium|high (high => approval to trigger)
    node_count: Mapped[int] = mapped_column(Integer, default=0)
    definition: Mapped[dict] = mapped_column(JSONB, default=dict)
    archived: Mapped[bool] = mapped_column(Boolean, default=False)
    n8n_updated_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    synced_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))


class WorkflowExecution(UUIDPk, Timestamps, Base):
    __tablename__ = "workflow_executions"
    workflow_id: Mapped[Optional[uuid.UUID]] = mapped_column(ForeignKey("workflows.id", ondelete="SET NULL"), index=True)
    n8n_workflow_id: Mapped[Optional[str]] = mapped_column(String(64), index=True)
    n8n_execution_id: Mapped[Optional[str]] = mapped_column(String(64), unique=True)
    status: Mapped[str] = mapped_column(String(20), default="pending", index=True)
    # pending|running|waiting|success|error|canceled|crashed
    mode: Mapped[Optional[str]] = mapped_column(String(30))  # webhook|trigger|manual|retry|...
    source: Mapped[str] = mapped_column(String(30), default="n8n")  # nexus|n8n|schedule|event|agent
    correlation_id: Mapped[Optional[str]] = mapped_column(String(64), index=True)
    input: Mapped[dict] = mapped_column(JSONB, default=dict)
    result: Mapped[Optional[dict]] = mapped_column(JSONB)
    error: Mapped[Optional[str]] = mapped_column(Text)
    error_node: Mapped[Optional[str]] = mapped_column(String(200))
    started_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), index=True)
    finished_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    retry_of_id: Mapped[Optional[uuid.UUID]] = mapped_column(ForeignKey("workflow_executions.id", ondelete="SET NULL"))
    agent_run_id: Mapped[Optional[uuid.UUID]] = mapped_column(ForeignKey("agent_runs.id", ondelete="SET NULL"))
    triggered_by: Mapped[Optional[uuid.UUID]] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    workflow: Mapped[Optional[Workflow]] = relationship(lazy="joined")


class EventSubscription(UUIDPk, Timestamps, Base):
    __tablename__ = "event_subscriptions"
    event_type: Mapped[str] = mapped_column(String(80), index=True)
    workflow_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("workflows.id", ondelete="CASCADE"))
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    filter: Mapped[dict] = mapped_column(JSONB, default=dict)  # simple equality filter on payload keys
    workflow: Mapped[Workflow] = relationship(lazy="joined")


class Schedule(UUIDPk, Timestamps, Base):
    __tablename__ = "schedules"
    name: Mapped[str] = mapped_column(String(200))
    cron: Mapped[str] = mapped_column(String(100))
    timezone: Mapped[str] = mapped_column(String(64), default="UTC")
    target_type: Mapped[str] = mapped_column(String(20))  # workflow|agent|report
    target_id: Mapped[Optional[uuid.UUID]] = mapped_column()
    payload: Mapped[dict] = mapped_column(JSONB, default=dict)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    last_run_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    next_run_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), index=True)
    last_status: Mapped[Optional[str]] = mapped_column(String(20))
    last_error: Mapped[Optional[str]] = mapped_column(Text)


class ApprovalRule(UUIDPk, Timestamps, Base):
    __tablename__ = "approval_rules"
    name: Mapped[str] = mapped_column(String(200))
    description: Mapped[str] = mapped_column(Text, default="")
    action_type: Mapped[str] = mapped_column(String(60), index=True)
    # send_email | trigger_workflow | approve_document | update_record | * (any)
    conditions: Mapped[list] = mapped_column(JSONB, default=list)  # [{field, op, value}] all must match
    required_role: Mapped[str] = mapped_column(String(20), default="manager")
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    priority: Mapped[int] = mapped_column(Integer, default=100)
    expires_hours: Mapped[int] = mapped_column(Integer, default=72)


class Approval(UUIDPk, Timestamps, Base):
    __tablename__ = "approvals"
    action_type: Mapped[str] = mapped_column(String(60), index=True)
    title: Mapped[str] = mapped_column(String(300))
    summary: Mapped[str] = mapped_column(Text, default="")
    reasoning: Mapped[str] = mapped_column(Text, default="")
    payload: Mapped[dict] = mapped_column(JSONB, default=dict)
    source_refs: Mapped[list] = mapped_column(JSONB, default=list)  # [{type, id, label}]
    risk_level: Mapped[str] = mapped_column(String(20), default="medium")
    status: Mapped[str] = mapped_column(String(20), default="pending", index=True)
    # pending|approved|rejected|expired|cancelled
    required_role: Mapped[str] = mapped_column(String(20), default="manager")
    rule_id: Mapped[Optional[uuid.UUID]] = mapped_column(ForeignKey("approval_rules.id", ondelete="SET NULL"))
    agent_run_id: Mapped[Optional[uuid.UUID]] = mapped_column(ForeignKey("agent_runs.id", ondelete="SET NULL"), index=True)
    tool_call_id: Mapped[Optional[str]] = mapped_column(String(120))
    document_id: Mapped[Optional[uuid.UUID]] = mapped_column(ForeignKey("documents.id", ondelete="SET NULL"))
    requested_by: Mapped[str] = mapped_column(String(100), default="system")  # agent slug | n8n | user email
    decided_by: Mapped[Optional[uuid.UUID]] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    decided_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    decision_note: Mapped[Optional[str]] = mapped_column(Text)
    expires_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    execution_status: Mapped[Optional[str]] = mapped_column(String(20))  # executed|failed after approval
    execution_result: Mapped[Optional[dict]] = mapped_column(JSONB)
