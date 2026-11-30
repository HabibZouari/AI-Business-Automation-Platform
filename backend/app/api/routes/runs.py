"""Agent execution history and run details (steps, approvals, child runs)."""
import uuid
from typing import Optional

from fastapi import APIRouter, HTTPException, Query, Request
from sqlalchemy import func, select

from app.agents import runtime
from app.api.deps import DB, CurrentUser, Operator
from app.core.rate_limit import client_ip
from app.models import Agent, AgentRun, AgentStep, Approval
from app.schemas.agents import RunDetail, RunListItem, StepOut
from app.schemas.common import Page
from app.services.audit import audit

router = APIRouter(prefix="/runs", tags=["runs"])


def _item(run: AgentRun) -> dict:
    data = RunListItem.model_validate({**{c: getattr(run, c) for c in RunListItem.model_fields if hasattr(run, c)}, "agent_name": run.agent.name, "agent_slug": run.agent.slug})
    return data.model_dump()


@router.get("", response_model=Page[RunListItem])
def list_runs(
    db: DB,
    _: CurrentUser,
    agent_id: Optional[uuid.UUID] = None,
    status: Optional[str] = None,
    trigger: Optional[str] = None,
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
):
    stmt = select(AgentRun)
    if agent_id:
        stmt = stmt.where(AgentRun.agent_id == agent_id)
    if status:
        stmt = stmt.where(AgentRun.status == status)
    if trigger:
        stmt = stmt.where(AgentRun.trigger == trigger)
    total = db.scalar(select(func.count()).select_from(stmt.subquery()))
    rows = db.scalars(stmt.order_by(AgentRun.created_at.desc()).limit(limit).offset(offset)).all()
    return {"items": [_item(r) for r in rows], "total": total, "limit": limit, "offset": offset}


@router.get("/{run_id}", response_model=RunDetail)
def get_run(run_id: uuid.UUID, db: DB, _: CurrentUser):
    run = db.get(AgentRun, run_id)
    if not run:
        raise HTTPException(404, "Run not found")
    steps = db.scalars(select(AgentStep).where(AgentStep.run_id == run_id).order_by(AgentStep.seq)).all()
    approvals = db.scalars(select(Approval).where(Approval.agent_run_id == run_id).order_by(Approval.created_at)).all()
    children = db.execute(
        select(AgentRun.id, AgentRun.status, Agent.name).join(Agent, Agent.id == AgentRun.agent_id).where(AgentRun.parent_run_id == run_id)
    ).all()
    return {
        **_item(run),
        "steps": [StepOut.model_validate(s).model_dump() for s in steps],
        "approvals": [{"id": str(a.id), "title": a.title, "status": a.status, "action_type": a.action_type, "created_at": a.created_at} for a in approvals],
        "children": [{"id": str(c[0]), "status": c[1], "agent_name": c[2]} for c in children],
    }


@router.post("/{run_id}/cancel", status_code=204)
def cancel(run_id: uuid.UUID, request: Request, db: DB, user: Operator):
    run = db.get(AgentRun, run_id)
    if not run:
        raise HTTPException(404, "Run not found")
    try:
        runtime.cancel_run(db, run)
    except ValueError as exc:
        raise HTTPException(400, str(exc))
    audit(db, "agent_run.cancel", user=user, resource_type="agent_run", resource_id=run.id, ip=client_ip(request))
    db.commit()


@router.post("/{run_id}/retry", status_code=202)
def retry(run_id: uuid.UUID, request: Request, db: DB, user: Operator):
    """Starts a fresh run of the same agent with the same input (failed/cancelled runs)."""
    run = db.get(AgentRun, run_id)
    if not run:
        raise HTTPException(404, "Run not found")
    if run.status not in ("failed", "cancelled"):
        raise HTTPException(400, "Only failed or cancelled runs can be retried")
    try:
        new_run = runtime.start_run(db, run.agent, dict(run.input or {}), trigger=run.trigger, user_id=user.id)
    except ValueError as exc:
        raise HTTPException(400, str(exc))
    audit(db, "agent_run.retry", user=user, resource_type="agent_run", resource_id=new_run.id, details={"retry_of": str(run.id)}, ip=client_ip(request))
    db.commit()
    return {"id": str(new_run.id), "status": new_run.status}
