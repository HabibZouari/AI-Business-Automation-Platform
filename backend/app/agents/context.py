"""Run context shared by graph nodes and tools, plus execution-step recording."""
import json
import time
import uuid
from contextlib import contextmanager
from dataclasses import dataclass, field
from typing import Any, Optional

from sqlalchemy import func, select, update
from sqlalchemy.dialects.postgresql import insert

from app.db.base import utcnow
from app.db.session import session_scope
from app.models import AgentRun, AgentStep
from app.services import realtime
from app.services.llm import LLMConfig

MAX_STORED_TEXT = 6000


@dataclass
class RunContext:
    run_id: uuid.UUID
    agent_id: uuid.UUID
    agent_slug: str
    agent_name: str
    template: str
    role: str
    instructions: str
    tools: list[str]
    allowed_workflows: list[str]
    collection_ids: list[uuid.UUID]
    llm_cfg: LLMConfig
    model: Optional[str]
    temperature: float
    max_steps: int
    input: dict[str, Any]
    depth: int = 0
    extra: dict[str, Any] = field(default_factory=dict)


def _clip(value: Any) -> Any:
    """Keeps stored step payloads bounded."""
    if value is None:
        return None
    text = json.dumps(value, default=str)
    if len(text) <= MAX_STORED_TEXT:
        return json.loads(text)
    return {"truncated": True, "preview": text[:MAX_STORED_TEXT]}


def record_step(
    run_id: uuid.UUID,
    type_: str,
    name: str,
    *,
    input: Any = None,
    output: Any = None,
    status: str = "ok",
    duration_ms: Optional[int] = None,
    tool_call_id: Optional[str] = None,
    tokens: tuple[int, int] = (0, 0),
) -> None:
    with session_scope() as db:
        seq = (db.scalar(select(func.max(AgentStep.seq)).where(AgentStep.run_id == run_id)) or 0) + 1
        stmt = insert(AgentStep).values(
            id=uuid.uuid4(),
            run_id=run_id,
            seq=seq,
            created_at=utcnow(),
            type=type_,
            name=name,
            tool_call_id=tool_call_id,
            input=_clip(input if isinstance(input, (dict, type(None))) else {"value": input}),
            output=_clip(output if isinstance(output, (dict, type(None))) else {"value": output}),
            status=status,
            duration_ms=duration_ms,
        )
        if tool_call_id:
            stmt = stmt.on_conflict_do_nothing(constraint="uq_agent_steps_run_tool_call")
        if db.execute(stmt).rowcount == 0:
            return  # already recorded (node re-executed after resume)
        values = {"steps_count": AgentRun.steps_count + 1}
        if type_ == "llm":
            values["llm_calls"] = AgentRun.llm_calls + 1
            values["input_tokens"] = AgentRun.input_tokens + tokens[0]
            values["output_tokens"] = AgentRun.output_tokens + tokens[1]
        db.execute(update(AgentRun).where(AgentRun.id == run_id).values(**values))
    realtime.publish("run_step", {"run_id": str(run_id), "type": type_, "name": name, "status": status})


def verified_actions(run_id: uuid.UUID) -> list[dict]:
    """Ground truth of what the run actually did, from recorded tool steps (not model claims)."""
    with session_scope() as db:
        steps = db.scalars(select(AgentStep).where(AgentStep.run_id == run_id, AgentStep.type == "tool").order_by(AgentStep.seq)).all()
        out = []
        for s in steps:
            result = (s.output or {}).get("result")
            out.append({"tool": s.name, "status": s.status, "result": result if s.status == "ok" else None, "error": (result or {}).get("error") if isinstance(result, dict) and s.status != "ok" else None})
        return out


def get_tool_step(run_id: uuid.UUID, tool_call_id: str) -> Optional[AgentStep]:
    with session_scope() as db:
        return db.scalar(select(AgentStep).where(AgentStep.run_id == run_id, AgentStep.tool_call_id == tool_call_id))


@contextmanager
def timed():
    holder = {"ms": 0}
    start = time.perf_counter()
    try:
        yield holder
    finally:
        holder["ms"] = int((time.perf_counter() - start) * 1000)


def usage_of(message: Any) -> tuple[int, int]:
    meta = getattr(message, "usage_metadata", None) or {}
    return int(meta.get("input_tokens", 0) or 0), int(meta.get("output_tokens", 0) or 0)
