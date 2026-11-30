"""Agent runtime: run lifecycle on top of LangGraph with a PostgreSQL checkpointer.

* start_run       — creates an AgentRun and enqueues it (after commit)
* execute_run     — builds the graph for the agent's template and invokes / resumes it
* run_child_agent — synchronous delegation used by the orchestrator (depth-limited)
State is checkpointed per run (thread_id = run id), so a run paused for approval — or
interrupted by a worker crash — resumes exactly where it stopped.
"""
import logging
import uuid
from typing import Any, Optional
from urllib.parse import urlsplit

import httpx
from langgraph.errors import GraphRecursionError
from langgraph.types import Command
from sqlalchemy import select

from app.agents import hooks
from app.agents.context import RunContext, record_step
from app.agents.graphs import document as document_graph
from app.agents.graphs import email as email_graph
from app.agents.graphs import orchestrator as orchestrator_graph
from app.agents.graphs import reporting as reporting_graph
from app.agents.graphs import tool_loop
from app.agents.graphs.common import RunCancelled
from app.core.config import settings
from app.core.logging import redact
from app.core.redis import get_redis
from app.db.base import utcnow
from app.db.hooks import on_commit
from app.db.session import session_scope
from app.models import Agent, AgentRun, Approval
from app.services import realtime
from app.services.events import emit_event
from app.services.integrations import get_integration, log_integration
from app.services.llm import LLMNotConfigured, load_llm_config

log = logging.getLogger("nexus.agents")

GRAPHS = {
    "email": email_graph,
    "document": document_graph,
    "reporting": reporting_graph,
    "operations": tool_loop,
    "custom": tool_loop,
    "orchestrator": orchestrator_graph,
}
TERMINAL = {"completed", "failed", "cancelled"}
MAX_DEPTH = 2
MAX_ATTEMPTS = 3

_checkpointer = None


def get_checkpointer():
    """One PostgresSaver per process (created lazily so Celery forks get their own pool)."""
    global _checkpointer
    if _checkpointer is None:
        from langgraph.checkpoint.postgres import PostgresSaver
        from psycopg.rows import dict_row
        from psycopg_pool import ConnectionPool

        dsn = settings.database_url.replace("postgresql+psycopg://", "postgresql://")
        pool = ConnectionPool(dsn, min_size=1, max_size=8, kwargs={"autocommit": True, "prepare_threshold": 0, "row_factory": dict_row}, open=True)
        _checkpointer = PostgresSaver(pool)
    return _checkpointer


def setup_checkpointer() -> None:
    get_checkpointer().setup()


class TransientRunError(Exception):
    """Retryable failure (provider outage, rate limit, network)."""


def _is_transient(exc: Exception) -> bool:
    try:
        import openai

        if isinstance(exc, (openai.APIConnectionError, openai.APITimeoutError, openai.RateLimitError, openai.InternalServerError)):
            return True
    except ImportError:  # pragma: no cover
        pass
    return isinstance(exc, (httpx.ConnectError, httpx.ReadTimeout))


# --- creation -----------------------------------------------------------------------------


def start_run(
    db,
    agent: Agent,
    input: dict,
    *,
    trigger: str = "manual",
    user_id: Optional[uuid.UUID] = None,
    callback_url: Optional[str] = None,
    parent_run_id: Optional[uuid.UUID] = None,
    enqueue: bool = True,
) -> AgentRun:
    if not agent.enabled:
        raise ValueError(f"Agent '{agent.name}' is disabled")
    run = AgentRun(agent_id=agent.id, status="queued", trigger=trigger, input=input, created_by=user_id, callback_url=callback_url, parent_run_id=parent_run_id)
    db.add(run)
    db.flush()
    run_id = run.id
    if enqueue:
        def _enqueue():
            from app.workers.tasks import execute_agent_run

            execute_agent_run.delay(str(run_id))
            realtime.publish("run", {"id": str(run_id), "status": "queued", "agent": agent.slug})

        on_commit(db, _enqueue)
    return run


def build_context(db, run: AgentRun, agent: Agent, depth: int = 0) -> RunContext:
    cfg = load_llm_config(db)
    return RunContext(
        run_id=run.id,
        agent_id=agent.id,
        agent_slug=agent.slug,
        agent_name=agent.name,
        template=agent.template,
        role=agent.role,
        instructions=agent.instructions,
        tools=list(agent.tools or []),
        allowed_workflows=list(agent.allowed_workflows or []),
        collection_ids=[c.id for c in agent.collections],
        llm_cfg=cfg,
        model=agent.model or None,
        temperature=agent.temperature,
        max_steps=max(1, min(agent.max_steps, 25)),
        input=dict(run.input or {}),
        depth=depth,
    )


# --- execution ----------------------------------------------------------------------------


def _set_status(run_id: uuid.UUID, status: str, *, output: Any = None, error: Optional[str] = None) -> Optional[AgentRun]:
    with session_scope() as db:
        run = db.get(AgentRun, run_id)
        if run is None:
            return None
        run.status = status
        if output is not None:
            run.output = output
        if error is not None:
            run.error = redact(error)[:4000]
        if status in TERMINAL:
            run.finished_at = utcnow()
            if status == "completed":
                emit_event(db, "agent_run.completed", {"run_id": str(run.id), "agent": run.agent.slug, "trigger": run.trigger})
            elif status == "failed":
                emit_event(db, "agent_run.failed", {"run_id": str(run.id), "agent": run.agent.slug, "error": run.error})
        db.flush()
        realtime.publish("run", {"id": str(run.id), "status": status, "agent": run.agent.slug})
        return run


def execute_run(run_id: uuid.UUID, resume_approval_id: Optional[uuid.UUID] = None, depth: int = 0, raise_transient: bool = True) -> str:
    """Runs (or resumes) a run to its next stable state. Returns the resulting status."""
    lock = get_redis().lock(f"run-lock:{run_id}", timeout=900, blocking_timeout=30)
    if not lock.acquire():
        raise TransientRunError("run is locked by another worker")
    try:
        return _execute_locked(run_id, resume_approval_id, depth, raise_transient)
    finally:
        try:
            lock.release()
        except Exception:
            pass


def _execute_locked(run_id, resume_approval_id, depth, raise_transient) -> str:
    with session_scope() as db:
        run = db.get(AgentRun, run_id)
        if run is None:
            log.warning("run %s not found", run_id)
            return "missing"
        if run.status in TERMINAL:
            return run.status
        agent = run.agent
        if not agent.enabled and resume_approval_id is None and run.status == "queued":
            run.status = "failed"
            run.error = "Agent is disabled"
            run.finished_at = utcnow()
            return "failed"
        ctx = build_context(db, run, agent, depth)
        run.status = "running"
        run.started_at = run.started_at or utcnow()
        run.attempts += 1
        run.model = ctx.model or ctx.llm_cfg.default_model
        attempts = run.attempts
        template = agent.template
        has_callback = bool(run.callback_url)
    realtime.publish("run", {"id": str(run_id), "status": "running"})

    module = GRAPHS.get(template)
    if module is None:
        _set_status(run_id, "failed", error=f"Unknown template '{template}'")
        return "failed"
    graph = module.build(ctx, get_checkpointer())
    config = {"configurable": {"thread_id": str(run_id)}, "recursion_limit": max(25, ctx.max_steps * 4 + 12)}

    try:
        snapshot = graph.get_state(config)
        if resume_approval_id is not None:
            record_step(run_id, "system", "resume", input={"approval_id": str(resume_approval_id)})
            graph.invoke(Command(resume={"approval_id": str(resume_approval_id)}), config)
        elif snapshot.next:
            record_step(run_id, "system", "continue", input={"next": list(snapshot.next)})
            graph.invoke(None, config)
        else:
            graph.invoke(module.initial_state(ctx), config)
        snapshot = graph.get_state(config)
    except RunCancelled:
        return "cancelled"
    except GraphRecursionError:
        _set_status(run_id, "failed", error=f"Stopped: exceeded the execution limit for {ctx.max_steps} steps.")
        _finish_side_effects(run_id, template, "failed", None, has_callback)
        return "failed"
    except LLMNotConfigured as exc:
        _set_status(run_id, "failed", error=str(exc))
        _finish_side_effects(run_id, template, "failed", None, has_callback)
        return "failed"
    except Exception as exc:
        if _is_transient(exc) and attempts < MAX_ATTEMPTS and raise_transient:
            _set_status(run_id, "queued", error=f"Transient error, will retry: {exc.__class__.__name__}")
            raise TransientRunError(str(exc)) from exc
        log.exception("run %s failed", run_id)
        _set_status(run_id, "failed", error=f"{exc.__class__.__name__}: {exc}")
        _finish_side_effects(run_id, template, "failed", None, has_callback)
        return "failed"

    if snapshot.next and any(t.interrupts for t in snapshot.tasks):
        _set_status(run_id, "awaiting_approval")
        return "awaiting_approval"
    output = snapshot.values.get("final") or {}
    try:
        hooks.on_completed(template, run_id, ctx.input, output)
    except Exception as exc:
        log.exception("completion hook failed for run %s", run_id)
        _set_status(run_id, "failed", output=output, error=f"Post-processing failed: {exc}")
        _finish_side_effects(run_id, template, "failed", output, has_callback)
        return "failed"
    _set_status(run_id, "completed", output=output)
    _finish_side_effects(run_id, template, "completed", output, has_callback)
    return "completed"


def _finish_side_effects(run_id, template, status, output, has_callback) -> None:
    if status == "failed":
        try:
            hooks.on_failed(template, run_id)
        except Exception:
            log.exception("failure hook failed for run %s", run_id)
    if has_callback:
        with session_scope() as db:
            run = db.get(AgentRun, run_id)
            input = dict(run.input or {})
            error = run.error
        payload = hooks.callback_payload(template, input, status, output)
        if error and status == "failed":
            payload["error"] = error
        send_run_callback(run_id, payload, final=True)


def mark_failed(run_id: uuid.UUID, error: str) -> None:
    with session_scope() as db:
        run = db.get(AgentRun, run_id)
        template = run.agent.template if run else None
        has_callback = bool(run and run.callback_url)
    _set_status(run_id, "failed", error=error)
    if template:
        _finish_side_effects(run_id, template, "failed", None, has_callback)


def cancel_run(db, run: AgentRun) -> None:
    if run.status in TERMINAL:
        raise ValueError(f"Run is already {run.status}")
    run.status = "cancelled"
    run.finished_at = utcnow()
    for approval in db.scalars(select(Approval).where(Approval.agent_run_id == run.id, Approval.status == "pending")):
        approval.status = "cancelled"
        approval.decided_at = utcnow()


# --- delegation ---------------------------------------------------------------------------


def run_child_agent(parent: RunContext, slug: str, task: str) -> dict:
    if parent.depth + 1 > MAX_DEPTH:
        return {"agent": slug, "status": "refused", "answer": f"Delegation depth limit ({MAX_DEPTH}) reached."}
    with session_scope() as db:
        agent = db.scalar(select(Agent).where(Agent.slug == slug))
        if agent is None or not agent.enabled:
            return {"agent": slug, "status": "refused", "answer": "Agent not found or disabled."}
        if agent.template in ("orchestrator", "document", "email") or agent.id == parent.agent_id:
            return {"agent": slug, "status": "refused", "answer": "This agent cannot be delegated to."}
        child = start_run(db, agent, {"task": task, "delegated_by": parent.agent_slug}, trigger="orchestrator", parent_run_id=parent.run_id, enqueue=False)
        child_id = child.id
    status = execute_run(child_id, depth=parent.depth + 1, raise_transient=False)
    with session_scope() as db:
        child = db.get(AgentRun, child_id)
        answer = (child.output or {}).get("answer") if child.output else child.error
    return {"agent": slug, "run_id": str(child_id), "status": status, "answer": answer}


# --- n8n resume callbacks -------------------------------------------------------------------


def _internal_callback_url(url: str) -> Optional[str]:
    """Only n8n waiting/webhook paths are allowed, and always on the configured n8n host (SSRF guard)."""
    parts = urlsplit(url)
    path = parts.path
    if not (path.startswith("/webhook-waiting/") or path.startswith("/webhook/") or path.startswith("/webhook-test/")):
        return None
    with session_scope() as db:
        base = get_integration(db, "n8n").config.get("webhook_base_url") or settings.n8n_base_url
    # Keep the query string: n8n signs resume URLs (?signature=...).
    return base.rstrip("/") + path + (f"?{parts.query}" if parts.query else "")


def send_run_callback(run_id: uuid.UUID, payload: dict, final: bool = False) -> None:
    from app.workers.tasks import deliver_run_callback

    with session_scope() as db:
        run = db.get(AgentRun, run_id)
        if not run or not run.callback_url or run.callback_sent_at:
            return
        run.callback_sent_at = utcnow()
    deliver_run_callback.delay(str(run_id), {"run_id": str(run_id), **payload})


def deliver_callback(run_id: uuid.UUID, payload: dict) -> None:
    with session_scope() as db:
        run = db.get(AgentRun, run_id)
        url = run.callback_url if run else None
    if not url:
        return
    target = _internal_callback_url(url)
    if target is None:
        log.warning("refusing callback to non-n8n url for run %s", run_id)
        return
    # n8n Wait nodes authenticate the resume call with the "Nexus Resume Auth" basic credential.
    resp = httpx.post(target, json=payload, auth=("nexus", settings.webhook_secret), headers={"X-Nexus-Webhook-Secret": settings.webhook_secret}, timeout=20)
    with session_scope() as db:
        log_integration(db, "n8n", "resume_callback", resp.status_code < 400, f"run {run_id}: HTTP {resp.status_code}")
    resp.raise_for_status()
