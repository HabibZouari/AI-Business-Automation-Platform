"""AI Agent Center: CRUD, tool catalog, templates, manual runs and orchestration."""
import uuid

from fastapi import APIRouter, HTTPException, Request
from sqlalchemy import case, func, select

from app.agents import runtime
from app.agents.templates import TEMPLATES
from app.agents.tools import builtin  # noqa: F401  (registers tools)
from app.agents.tools.registry import TOOLS
from app.api.deps import DB, CurrentUser, Manager, Operator
from app.core.rate_limit import client_ip
from app.models import Agent, AgentRun, KnowledgeCollection
from app.schemas.agents import AgentCreate, AgentStats, AgentUpdate, AgentWithStats, RunOut, RunRequest
from app.services.audit import audit

router = APIRouter(prefix="/agents", tags=["agents"])


def _stats(db, agent_ids: list[uuid.UUID]) -> dict[uuid.UUID, AgentStats]:
    rows = db.execute(
        select(
            AgentRun.agent_id,
            func.count(),
            func.count(case((AgentRun.status == "completed", 1))),
            func.count(case((AgentRun.status == "failed", 1))),
            func.count(case((AgentRun.status == "awaiting_approval", 1))),
            func.max(AgentRun.created_at),
            func.coalesce(func.sum(AgentRun.input_tokens + AgentRun.output_tokens), 0),
        )
        .where(AgentRun.agent_id.in_(agent_ids))
        .group_by(AgentRun.agent_id)
    ).all()
    out = {aid: AgentStats() for aid in agent_ids}
    for r in rows:
        out[r[0]] = AgentStats(runs_total=r[1], runs_completed=r[2], runs_failed=r[3], runs_awaiting_approval=r[4], last_run_at=r[5], tokens_total=int(r[6]))
    return out


def _with_stats(db, agents: list[Agent]) -> list[AgentWithStats]:
    stats = _stats(db, [a.id for a in agents])
    return [AgentWithStats.model_validate({**_agent_dict(a), "stats": stats[a.id]}) for a in agents]


def _agent_dict(a: Agent) -> dict:
    return {
        "id": a.id,
        "slug": a.slug,
        "name": a.name,
        "description": a.description,
        "role": a.role,
        "template": a.template,
        "instructions": a.instructions,
        "model": a.model,
        "temperature": a.temperature,
        "tools": a.tools or [],
        "allowed_workflows": a.allowed_workflows or [],
        "max_steps": a.max_steps,
        "enabled": a.enabled,
        "is_system": a.is_system,
        "collections": [{"id": c.id, "name": c.name} for c in a.collections],
        "created_at": a.created_at,
        "updated_at": a.updated_at,
    }


def _validate_tools(template: str, tools: list[str]) -> None:
    unknown = [t for t in tools if t not in TOOLS]
    if unknown:
        raise HTTPException(422, f"Unknown tools: {', '.join(unknown)}")
    disallowed = [t for t in tools if TOOLS[t].templates and template not in TOOLS[t].templates]
    if disallowed:
        raise HTTPException(422, f"Tools not available for the '{template}' template: {', '.join(disallowed)}")


def _set_collections(db, agent: Agent, ids: list[uuid.UUID]) -> None:
    cols = db.scalars(select(KnowledgeCollection).where(KnowledgeCollection.id.in_(ids))).all() if ids else []
    if len(cols) != len(set(ids)):
        raise HTTPException(422, "Unknown knowledge collection")
    agent.collections = list(cols)


@router.get("/tools")
def list_tools(_: CurrentUser):
    return [t.public() for t in TOOLS.values()]


@router.get("/templates")
def list_templates(_: CurrentUser):
    return [{"key": k, **v} for k, v in TEMPLATES.items()]


@router.get("", response_model=list[AgentWithStats])
def list_agents(db: DB, _: CurrentUser):
    agents = db.scalars(select(Agent).order_by(Agent.is_system.desc(), Agent.name)).all()
    return _with_stats(db, agents)


@router.get("/{agent_id}", response_model=AgentWithStats)
def get_agent(agent_id: uuid.UUID, db: DB, _: CurrentUser):
    agent = db.get(Agent, agent_id)
    if not agent:
        raise HTTPException(404, "Agent not found")
    return _with_stats(db, [agent])[0]


@router.post("", response_model=AgentWithStats, status_code=201)
def create_agent(body: AgentCreate, request: Request, db: DB, user: Manager):
    if db.scalar(select(Agent).where(Agent.slug == body.slug)):
        raise HTTPException(409, "An agent with this slug already exists")
    tools = body.tools if body.tools is not None else TEMPLATES[body.template]["default_tools"]
    _validate_tools(body.template, tools)
    agent = Agent(
        slug=body.slug,
        name=body.name,
        description=body.description,
        role=body.role,
        template=body.template,
        instructions=body.instructions,
        model=body.model or None,
        temperature=body.temperature,
        tools=tools,
        allowed_workflows=body.allowed_workflows,
        max_steps=body.max_steps,
        enabled=body.enabled,
    )
    db.add(agent)
    _set_collections(db, agent, body.collection_ids)
    db.flush()
    audit(db, "agent.create", user=user, resource_type="agent", resource_id=agent.id, details={"slug": agent.slug, "tools": tools}, ip=client_ip(request))
    db.commit()
    return _with_stats(db, [agent])[0]


@router.patch("/{agent_id}", response_model=AgentWithStats)
def update_agent(agent_id: uuid.UUID, body: AgentUpdate, request: Request, db: DB, user: Manager):
    agent = db.get(Agent, agent_id)
    if not agent:
        raise HTTPException(404, "Agent not found")
    changes = body.model_dump(exclude_unset=True)
    if "tools" in changes and changes["tools"] is not None:
        _validate_tools(agent.template, changes["tools"])
    if "collection_ids" in changes:
        _set_collections(db, agent, changes.pop("collection_ids") or [])
    for k, v in changes.items():
        if v is not None or k == "model":
            setattr(agent, k, v)
    audit(db, "agent.update", user=user, resource_type="agent", resource_id=agent.id, details={k: v for k, v in changes.items() if k != "instructions"}, ip=client_ip(request))
    db.commit()
    db.refresh(agent)
    return _with_stats(db, [agent])[0]


@router.delete("/{agent_id}", status_code=204)
def delete_agent(agent_id: uuid.UUID, request: Request, db: DB, user: Manager):
    agent = db.get(Agent, agent_id)
    if not agent:
        raise HTTPException(404, "Agent not found")
    if agent.is_system:
        raise HTTPException(400, "System agents cannot be deleted; disable them instead")
    audit(db, "agent.delete", user=user, resource_type="agent", resource_id=agent.id, details={"slug": agent.slug}, ip=client_ip(request))
    db.delete(agent)
    db.commit()


@router.post("/{agent_id}/run", response_model=RunOut, status_code=202)
def run_agent(agent_id: uuid.UUID, body: RunRequest, request: Request, db: DB, user: Operator):
    agent = db.get(Agent, agent_id)
    if not agent:
        raise HTTPException(404, "Agent not found")
    if agent.template in ("email", "document"):
        raise HTTPException(400, f"The {agent.template} agent runs on {'emails' if agent.template == 'email' else 'uploaded documents'}; trigger it from that module.")
    try:
        run = runtime.start_run(db, agent, {"task": body.task, "context": body.context}, trigger="manual", user_id=user.id)
    except ValueError as exc:
        raise HTTPException(400, str(exc))
    audit(db, "agent.run", user=user, resource_type="agent_run", resource_id=run.id, details={"agent": agent.slug}, ip=client_ip(request))
    db.commit()
    return run


@router.post("/orchestrate", response_model=RunOut, status_code=202)
def orchestrate(body: RunRequest, request: Request, db: DB, user: Operator):
    agent = db.scalar(select(Agent).where(Agent.template == "orchestrator"))
    if not agent:
        raise HTTPException(404, "Orchestrator agent not found")
    try:
        run = runtime.start_run(db, agent, {"task": body.task, "context": body.context}, trigger="manual", user_id=user.id)
    except ValueError as exc:
        raise HTTPException(400, str(exc))
    audit(db, "agent.orchestrate", user=user, resource_type="agent_run", resource_id=run.id, ip=client_ip(request))
    db.commit()
    return run
