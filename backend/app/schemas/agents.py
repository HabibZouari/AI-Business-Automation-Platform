import uuid
from datetime import datetime
from typing import Any, Optional

from pydantic import BaseModel, Field, field_validator

from app.schemas.common import ORM

SLUG = r"^[a-z0-9][a-z0-9\-]{1,78}$"


class CollectionRef(ORM):
    id: uuid.UUID
    name: str


class AgentOut(ORM):
    id: uuid.UUID
    slug: str
    name: str
    description: str
    role: str
    template: str
    instructions: str
    model: Optional[str]
    temperature: float
    tools: list[str]
    allowed_workflows: list[str]
    max_steps: int
    enabled: bool
    is_system: bool
    collections: list[CollectionRef]
    created_at: datetime
    updated_at: datetime


class AgentStats(BaseModel):
    runs_total: int = 0
    runs_completed: int = 0
    runs_failed: int = 0
    runs_awaiting_approval: int = 0
    last_run_at: Optional[datetime] = None
    tokens_total: int = 0


class AgentWithStats(AgentOut):
    stats: AgentStats


class AgentCreate(BaseModel):
    slug: str = Field(..., pattern=SLUG)
    name: str = Field(..., min_length=2, max_length=120)
    description: str = Field("", max_length=2000)
    role: str = Field("", max_length=200)
    template: str = Field("custom", pattern="^(email|reporting|operations|custom)$")
    instructions: str = Field("", max_length=20000)
    model: Optional[str] = Field(None, max_length=100)
    temperature: float = Field(0.2, ge=0, le=2)
    tools: Optional[list[str]] = None
    allowed_workflows: list[str] = Field(default_factory=list)
    max_steps: int = Field(8, ge=1, le=25)
    enabled: bool = True
    collection_ids: list[uuid.UUID] = Field(default_factory=list)


class AgentUpdate(BaseModel):
    name: Optional[str] = Field(None, min_length=2, max_length=120)
    description: Optional[str] = Field(None, max_length=2000)
    role: Optional[str] = Field(None, max_length=200)
    instructions: Optional[str] = Field(None, max_length=20000)
    model: Optional[str] = Field(None, max_length=100)
    temperature: Optional[float] = Field(None, ge=0, le=2)
    tools: Optional[list[str]] = None
    allowed_workflows: Optional[list[str]] = None
    max_steps: Optional[int] = Field(None, ge=1, le=25)
    enabled: Optional[bool] = None
    collection_ids: Optional[list[uuid.UUID]] = None

    @field_validator("model")
    @classmethod
    def _empty_model(cls, v):
        return v or None


class RunRequest(BaseModel):
    task: str = Field(..., min_length=3, max_length=20000)
    context: Optional[dict[str, Any]] = None


class RunOut(ORM):
    id: uuid.UUID
    agent_id: uuid.UUID
    status: str
    trigger: str
    input: dict
    output: Optional[dict]
    error: Optional[str]
    steps_count: int
    llm_calls: int
    input_tokens: int
    output_tokens: int
    model: Optional[str]
    parent_run_id: Optional[uuid.UUID]
    created_at: datetime
    started_at: Optional[datetime]
    finished_at: Optional[datetime]
    attempts: int


class RunListItem(RunOut):
    agent_name: str
    agent_slug: str


class StepOut(ORM):
    id: uuid.UUID
    seq: int
    created_at: datetime
    type: str
    name: str
    tool_call_id: Optional[str]
    input: Optional[dict]
    output: Optional[dict]
    status: str
    duration_ms: Optional[int]


class RunDetail(RunListItem):
    steps: list[StepOut]
    approvals: list[dict]
    children: list[dict]
