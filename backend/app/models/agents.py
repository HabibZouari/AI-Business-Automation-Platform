"""Agents, runs, steps, emails, reports."""
import uuid
from datetime import datetime
from typing import Optional

from sqlalchemy import Boolean, DateTime, Float, ForeignKey, Integer, String, Text, UniqueConstraint, Table, Column
from sqlalchemy.dialects.postgresql import ARRAY, JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base, Timestamps, UUIDPk

agent_knowledge = Table(
    "agent_knowledge",
    Base.metadata,
    Column("agent_id", UUID(as_uuid=True), ForeignKey("agents.id", ondelete="CASCADE"), primary_key=True),
    Column("collection_id", UUID(as_uuid=True), ForeignKey("knowledge_collections.id", ondelete="CASCADE"), primary_key=True),
)


class Agent(UUIDPk, Timestamps, Base):
    __tablename__ = "agents"
    slug: Mapped[str] = mapped_column(String(80), unique=True, index=True)
    name: Mapped[str] = mapped_column(String(120))
    description: Mapped[str] = mapped_column(Text, default="")
    role: Mapped[str] = mapped_column(String(200), default="")
    template: Mapped[str] = mapped_column(String(30))  # email|document|reporting|operations|custom
    instructions: Mapped[str] = mapped_column(Text, default="")
    model: Mapped[Optional[str]] = mapped_column(String(100))  # None -> provider default
    temperature: Mapped[float] = mapped_column(Float, default=0.2)
    tools: Mapped[list[str]] = mapped_column(ARRAY(String(80)), default=list)
    allowed_workflows: Mapped[list[str]] = mapped_column(ARRAY(String(80)), default=list)  # workflow keys
    max_steps: Mapped[int] = mapped_column(Integer, default=8)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    is_system: Mapped[bool] = mapped_column(Boolean, default=False)
    config: Mapped[dict] = mapped_column(JSONB, default=dict)
    collections = relationship("KnowledgeCollection", secondary=agent_knowledge, lazy="selectin")


class AgentRun(UUIDPk, Timestamps, Base):
    __tablename__ = "agent_runs"
    agent_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("agents.id", ondelete="CASCADE"), index=True)
    status: Mapped[str] = mapped_column(String(30), default="queued", index=True)
    # queued|running|awaiting_approval|completed|failed|cancelled
    trigger: Mapped[str] = mapped_column(String(30), default="manual")  # manual|n8n|schedule|event|orchestrator|api
    input: Mapped[dict] = mapped_column(JSONB, default=dict)
    output: Mapped[Optional[dict]] = mapped_column(JSONB)
    error: Mapped[Optional[str]] = mapped_column(Text)
    steps_count: Mapped[int] = mapped_column(Integer, default=0)
    llm_calls: Mapped[int] = mapped_column(Integer, default=0)
    input_tokens: Mapped[int] = mapped_column(Integer, default=0)
    output_tokens: Mapped[int] = mapped_column(Integer, default=0)
    model: Mapped[Optional[str]] = mapped_column(String(100))
    parent_run_id: Mapped[Optional[uuid.UUID]] = mapped_column(ForeignKey("agent_runs.id", ondelete="SET NULL"))
    callback_url: Mapped[Optional[str]] = mapped_column(String(1000))
    callback_sent_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    created_by: Mapped[Optional[uuid.UUID]] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    started_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    agent: Mapped[Agent] = relationship(lazy="joined")
    steps = relationship("AgentStep", order_by="AgentStep.seq", cascade="all, delete-orphan", lazy="noload")


class AgentStep(UUIDPk, Base):
    __tablename__ = "agent_steps"
    __table_args__ = (UniqueConstraint("run_id", "tool_call_id", name="uq_agent_steps_run_tool_call"),)
    run_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("agent_runs.id", ondelete="CASCADE"), index=True)
    seq: Mapped[int] = mapped_column(Integer)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    type: Mapped[str] = mapped_column(String(20))  # llm|tool|approval|system|node
    name: Mapped[str] = mapped_column(String(120))
    tool_call_id: Mapped[Optional[str]] = mapped_column(String(120))
    input: Mapped[Optional[dict]] = mapped_column(JSONB)
    output: Mapped[Optional[dict]] = mapped_column(JSONB)
    status: Mapped[str] = mapped_column(String(20), default="ok")  # ok|error|pending|rejected
    duration_ms: Mapped[Optional[int]] = mapped_column(Integer)


class EmailMessage(UUIDPk, Timestamps, Base):
    __tablename__ = "email_messages"
    message_id: Mapped[Optional[str]] = mapped_column(String(500), unique=True)
    from_address: Mapped[str] = mapped_column(String(320), index=True)
    from_name: Mapped[Optional[str]] = mapped_column(String(200))
    to_address: Mapped[Optional[str]] = mapped_column(String(1000))
    subject: Mapped[str] = mapped_column(String(1000), default="")
    body: Mapped[str] = mapped_column(Text, default="")
    received_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    source: Mapped[str] = mapped_column(String(40), default="n8n")
    status: Mapped[str] = mapped_column(String(30), default="received", index=True)
    # received|processing|analyzed|actioned|failed
    category: Mapped[Optional[str]] = mapped_column(String(60), index=True)
    priority: Mapped[Optional[str]] = mapped_column(String(20))
    sentiment: Mapped[Optional[str]] = mapped_column(String(20))
    summary: Mapped[Optional[str]] = mapped_column(Text)
    entities: Mapped[dict] = mapped_column(JSONB, default=dict)
    requires_response: Mapped[Optional[bool]] = mapped_column(Boolean)
    suggested_reply: Mapped[Optional[str]] = mapped_column(Text)
    confidence: Mapped[Optional[float]] = mapped_column(Float)
    agent_run_id: Mapped[Optional[uuid.UUID]] = mapped_column(ForeignKey("agent_runs.id", ondelete="SET NULL"))
    n8n_execution_id: Mapped[Optional[str]] = mapped_column(String(64))
    analyzed_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))


class Report(UUIDPk, Timestamps, Base):
    __tablename__ = "reports"
    title: Mapped[str] = mapped_column(String(300))
    period_start: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    period_end: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    status: Mapped[str] = mapped_column(String(20), default="pending")  # pending|completed|failed
    metrics: Mapped[dict] = mapped_column(JSONB, default=dict)
    narrative: Mapped[Optional[str]] = mapped_column(Text)
    highlights: Mapped[list] = mapped_column(JSONB, default=list)
    recommendations: Mapped[list] = mapped_column(JSONB, default=list)
    anomalies: Mapped[list] = mapped_column(JSONB, default=list)
    source: Mapped[str] = mapped_column(String(30), default="manual")  # manual|schedule|n8n
    agent_run_id: Mapped[Optional[uuid.UUID]] = mapped_column(ForeignKey("agent_runs.id", ondelete="SET NULL"))
    created_by: Mapped[Optional[uuid.UUID]] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
