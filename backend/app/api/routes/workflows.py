"""Workflow Automation Center: n8n connection, workflows, executions, events, schedules."""
import uuid
from typing import Any, Optional

from fastapi import APIRouter, HTTPException, Query, Request
from pydantic import BaseModel, Field
from sqlalchemy import func, or_, select

from app.api.deps import DB, Admin, CurrentUser, Manager, Operator
from app.core.rate_limit import client_ip
from app.models import AppSetting, Event, EventSubscription, Schedule, Workflow, WorkflowExecution
from app.services import approvals as approval_svc
from app.services import schedules as schedule_svc
from app.services import workflows as svc
from app.services.audit import audit
from app.services.events import EVENT_TYPES
from app.services.integrations import get_integration
from app.services.n8n import N8nClient, N8nError, N8nNotConfigured

router = APIRouter(tags=["workflows"])


def _wf_dict(w: Workflow, stats: dict | None = None) -> dict:
    return {
        "id": str(w.id),
        "n8n_workflow_id": w.n8n_workflow_id,
        "key": w.key,
        "name": w.name,
        "description": w.description,
        "active": w.active,
        "archived": w.archived,
        "tags": w.tags,
        "trigger_types": w.trigger_types,
        "webhook_path": w.webhook_path,
        "risk_level": w.risk_level,
        "node_count": w.node_count,
        "synced_at": w.synced_at,
        "n8n_updated_at": w.n8n_updated_at,
        "stats": stats or {},
    }


def _exec_dict(e: WorkflowExecution) -> dict:
    duration = (e.finished_at - e.started_at).total_seconds() if e.finished_at and e.started_at else None
    return {
        "id": str(e.id),
        "workflow_id": str(e.workflow_id) if e.workflow_id else None,
        "workflow_name": e.workflow.name if e.workflow else None,
        "n8n_workflow_id": e.n8n_workflow_id,
        "n8n_execution_id": e.n8n_execution_id,
        "status": e.status,
        "mode": e.mode,
        "source": e.source,
        "input": e.input,
        "result": e.result,
        "error": e.error,
        "error_node": e.error_node,
        "started_at": e.started_at,
        "finished_at": e.finished_at,
        "duration_seconds": round(duration, 2) if duration is not None else None,
        "agent_run_id": str(e.agent_run_id) if e.agent_run_id else None,
        "retry_of_id": str(e.retry_of_id) if e.retry_of_id else None,
    }


def _client(db) -> N8nClient:
    try:
        return N8nClient.from_db(db)
    except N8nNotConfigured as exc:
        raise HTTPException(409, str(exc))


# --- connection -------------------------------------------------------------------------------


@router.get("/workflows/connection")
def connection(db: DB, _: CurrentUser):
    eff = get_integration(db, "n8n")
    client = N8nClient(eff.config.get("base_url"), eff.secrets.get("api_key", ""))
    reachable = client.healthz()
    pack = db.get(AppSetting, "n8n_pack")
    return {
        "base_url": eff.config.get("base_url"),
        "editor_url": eff.config.get("editor_url"),
        "reachable": reachable,
        "has_api_key": bool(eff.secrets.get("api_key")),
        "status": eff.status,
        "last_checked_at": eff.record.last_checked_at if eff.record else None,
        "last_error": eff.record.last_error if eff.record else None,
        "pack_installed": bool(pack and (pack.value or {}).get("workflows")),
    }


# --- workflows --------------------------------------------------------------------------------


@router.get("/workflows")
def list_workflows(db: DB, _: CurrentUser, include_archived: bool = False):
    stmt = select(Workflow)
    if not include_archived:
        stmt = stmt.where(Workflow.archived.is_(False))
    rows = db.scalars(stmt.order_by(Workflow.key.is_(None), Workflow.name)).all()
    stats = {
        r[0]: {"executions": r[1], "success": r[2], "failed": r[3], "last_execution_at": r[4]}
        for r in db.execute(
            select(
                WorkflowExecution.workflow_id,
                func.count(),
                func.count().filter(WorkflowExecution.status == "success"),
                func.count().filter(WorkflowExecution.status.in_(["error", "crashed"])),
                func.max(WorkflowExecution.started_at),
            ).group_by(WorkflowExecution.workflow_id)
        )
    }
    return [_wf_dict(w, stats.get(w.id)) for w in rows]


@router.post("/workflows/sync")
def sync(request: Request, db: DB, user: Operator):
    client = _client(db)
    try:
        count = svc.sync_workflows(db, client)
        failures = svc.sync_executions(db, client)
    except N8nError as exc:
        raise HTTPException(502, str(exc))
    db.commit()
    return {"workflows": count, "new_failures": failures}


@router.post("/workflows/install-pack")
def install_pack(request: Request, db: DB, user: Admin):
    try:
        result = svc.install_pack(db, activate=True)
    except N8nNotConfigured as exc:
        raise HTTPException(409, str(exc))
    except N8nError as exc:
        db.commit()  # keep credential ids already created so a retry does not duplicate them
        raise HTTPException(502, str(exc))
    audit(db, "workflow.install_pack", user=user, details=result, ip=client_ip(request))
    db.commit()
    return result


class WorkflowUpdate(BaseModel):
    risk_level: Optional[str] = Field(None, pattern="^(low|medium|high)$")
    description: Optional[str] = Field(None, max_length=2000)
    key: Optional[str] = Field(None, pattern=r"^[a-z0-9][a-z0-9\-]{1,78}$")


@router.patch("/workflows/{workflow_id}")
def update_workflow(workflow_id: uuid.UUID, body: WorkflowUpdate, request: Request, db: DB, user: Manager):
    wf = db.get(Workflow, workflow_id)
    if not wf:
        raise HTTPException(404, "Workflow not found")
    changes = body.model_dump(exclude_unset=True)
    if "key" in changes and changes["key"] and db.scalar(select(Workflow).where(Workflow.key == changes["key"], Workflow.id != wf.id)):
        raise HTTPException(409, "Key already in use")
    for k, v in changes.items():
        setattr(wf, k, v)
    audit(db, "workflow.update", user=user, resource_type="workflow", resource_id=wf.id, details=changes, ip=client_ip(request))
    db.commit()
    return _wf_dict(wf)


def _toggle(workflow_id, db, user, request, activate: bool):
    wf = db.get(Workflow, workflow_id)
    if not wf:
        raise HTTPException(404, "Workflow not found")
    client = _client(db)
    try:
        client.activate(wf.n8n_workflow_id) if activate else client.deactivate(wf.n8n_workflow_id)
        svc.sync_workflows(db, client)
    except N8nError as exc:
        raise HTTPException(502, str(exc))
    audit(db, "workflow.activate" if activate else "workflow.deactivate", user=user, resource_type="workflow", resource_id=wf.id, ip=client_ip(request))
    db.commit()
    db.refresh(wf)
    return _wf_dict(wf)


@router.post("/workflows/{workflow_id}/activate")
def activate(workflow_id: uuid.UUID, request: Request, db: DB, user: Manager):
    return _toggle(workflow_id, db, user, request, True)


@router.post("/workflows/{workflow_id}/deactivate")
def deactivate(workflow_id: uuid.UUID, request: Request, db: DB, user: Manager):
    return _toggle(workflow_id, db, user, request, False)


class TriggerIn(BaseModel):
    payload: dict[str, Any] = Field(default_factory=dict)
    reason: str = Field("", max_length=1000)


@router.post("/workflows/{workflow_id}/trigger", status_code=202)
def trigger(workflow_id: uuid.UUID, body: TriggerIn, request: Request, db: DB, user: Operator):
    wf = db.get(Workflow, workflow_id)
    if not wf:
        raise HTTPException(404, "Workflow not found")
    rule = approval_svc.evaluate(db, "trigger_workflow", {"workflow_key": wf.key or wf.n8n_workflow_id, "workflow_risk": wf.risk_level})
    if rule is not None:
        approval = approval_svc.create_approval(
            db,
            action_type="trigger_workflow",
            title=f"Run workflow '{wf.name}'",
            summary=f"Requested by {user.email}.\nPayload: {body.payload}",
            reasoning=body.reason or "Manual trigger of a high-impact workflow.",
            payload={"workflow_key": wf.key or wf.n8n_workflow_id, "payload": body.payload},
            rule=rule,
            risk_level=wf.risk_level,
            requested_by=user.email,
        )
        audit(db, "workflow.trigger_requested", user=user, resource_type="workflow", resource_id=wf.id, ip=client_ip(request))
        db.commit()
        return {"approval_required": True, "approval_id": str(approval.id)}
    try:
        execution = svc.trigger_workflow(db, wf, body.payload, source="nexus", user_id=user.id)
    except svc.WorkflowError as exc:
        db.commit()  # keep the failed execution record
        raise HTTPException(502, str(exc))
    audit(db, "workflow.trigger", user=user, resource_type="workflow", resource_id=wf.id, details={"execution_id": str(execution.id)}, ip=client_ip(request))
    db.commit()
    return {"approval_required": False, "execution": _exec_dict(execution)}


@router.get("/workflows/{workflow_id}/export")
def export(workflow_id: uuid.UUID, db: DB, _: Operator):
    wf = db.get(Workflow, workflow_id)
    if not wf:
        raise HTTPException(404, "Workflow not found")
    try:
        return svc.export_workflow(db, wf)
    except (N8nError, N8nNotConfigured) as exc:
        raise HTTPException(502, str(exc))


class ImportIn(BaseModel):
    definition: dict[str, Any]
    activate: bool = False


@router.post("/workflows/import", status_code=201)
def import_wf(body: ImportIn, request: Request, db: DB, user: Admin):
    try:
        wf = svc.import_workflow(db, body.definition, body.activate)
    except svc.WorkflowError as exc:
        raise HTTPException(422, str(exc))
    except N8nNotConfigured as exc:
        raise HTTPException(409, str(exc))
    except N8nError as exc:
        raise HTTPException(502, str(exc))
    audit(db, "workflow.import", user=user, resource_type="workflow", resource_id=wf.id if wf else None, ip=client_ip(request))
    db.commit()
    return _wf_dict(wf) if wf else {}


# --- executions -------------------------------------------------------------------------------


@router.get("/executions")
def list_executions(
    db: DB,
    _: CurrentUser,
    workflow_id: Optional[uuid.UUID] = None,
    status: Optional[str] = None,
    source: Optional[str] = None,
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
):
    stmt = select(WorkflowExecution)
    if workflow_id:
        stmt = stmt.where(WorkflowExecution.workflow_id == workflow_id)
    if status:
        stmt = stmt.where(WorkflowExecution.status.in_(status.split(",")))
    if source:
        stmt = stmt.where(WorkflowExecution.source == source)
    total = db.scalar(select(func.count()).select_from(stmt.subquery()))
    rows = db.scalars(stmt.order_by(WorkflowExecution.started_at.desc().nulls_last()).limit(limit).offset(offset)).all()
    counts = dict(db.execute(select(WorkflowExecution.status, func.count()).group_by(WorkflowExecution.status)).all())
    return {"items": [_exec_dict(e) for e in rows], "total": total, "limit": limit, "offset": offset, "counts": counts}


@router.get("/executions/{execution_id}")
def get_execution(execution_id: uuid.UUID, db: DB, _: CurrentUser):
    e = db.get(WorkflowExecution, execution_id)
    if not e:
        raise HTTPException(404, "Execution not found")
    out = _exec_dict(e)
    eff = get_integration(db, "n8n")
    if e.n8n_execution_id and e.n8n_workflow_id:
        out["n8n_url"] = f"{(eff.config.get('editor_url') or '').rstrip('/')}/workflow/{e.n8n_workflow_id}/executions/{e.n8n_execution_id}"
    return out


@router.post("/executions/{execution_id}/rerun", status_code=202)
def rerun(execution_id: uuid.UUID, request: Request, db: DB, user: Operator):
    """Re-triggers the workflow with the original Nexus payload (retry after failure)."""
    e = db.get(WorkflowExecution, execution_id)
    if not e or not e.workflow:
        raise HTTPException(404, "Execution or workflow not found")
    payload = {k: v for k, v in (e.input or {}).items() if k != "_nexus"}
    try:
        new = svc.trigger_workflow(db, e.workflow, payload, source="retry", user_id=user.id, retry_of_id=e.id)
    except svc.WorkflowError as exc:
        db.commit()
        raise HTTPException(502, str(exc))
    audit(db, "workflow.rerun", user=user, resource_type="workflow_execution", resource_id=new.id, details={"retry_of": str(e.id)}, ip=client_ip(request))
    db.commit()
    return _exec_dict(new)


# --- events & subscriptions ---------------------------------------------------------------------


@router.get("/events")
def list_events(db: DB, _: CurrentUser, type: Optional[str] = None, limit: int = Query(50, ge=1, le=200)):
    stmt = select(Event)
    if type:
        stmt = stmt.where(Event.type == type)
    rows = db.scalars(stmt.order_by(Event.created_at.desc()).limit(limit)).all()
    return [{"id": str(e.id), "type": e.type, "source": e.source, "payload": e.payload, "dispatched_to": e.dispatched_to, "created_at": e.created_at} for e in rows]


@router.get("/event-types")
def event_types(_: CurrentUser):
    return [{"type": k, "description": v} for k, v in EVENT_TYPES.items()]


class SubscriptionIn(BaseModel):
    event_type: str
    workflow_id: uuid.UUID
    enabled: bool = True
    filter: dict[str, Any] = Field(default_factory=dict)


def _sub_dict(s: EventSubscription) -> dict:
    return {"id": str(s.id), "event_type": s.event_type, "workflow_id": str(s.workflow_id), "workflow_name": s.workflow.name if s.workflow else None, "enabled": s.enabled, "filter": s.filter, "created_at": s.created_at}


@router.get("/event-subscriptions")
def list_subscriptions(db: DB, _: CurrentUser):
    return [_sub_dict(s) for s in db.scalars(select(EventSubscription).order_by(EventSubscription.event_type))]


@router.post("/event-subscriptions", status_code=201)
def create_subscription(body: SubscriptionIn, request: Request, db: DB, user: Manager):
    if body.event_type not in EVENT_TYPES:
        raise HTTPException(422, "Unknown event type")
    wf = db.get(Workflow, body.workflow_id)
    if not wf or not wf.webhook_path:
        raise HTTPException(422, "Workflow not found or has no webhook trigger")
    sub = EventSubscription(**body.model_dump())
    db.add(sub)
    db.flush()
    audit(db, "event_subscription.create", user=user, resource_type="event_subscription", resource_id=sub.id, details={"event_type": body.event_type, "workflow": wf.name}, ip=client_ip(request))
    db.commit()
    db.refresh(sub)
    return _sub_dict(sub)


@router.patch("/event-subscriptions/{sub_id}")
def toggle_subscription(sub_id: uuid.UUID, body: dict, db: DB, user: Manager):
    sub = db.get(EventSubscription, sub_id)
    if not sub:
        raise HTTPException(404, "Subscription not found")
    if "enabled" in body:
        sub.enabled = bool(body["enabled"])
    db.commit()
    return _sub_dict(sub)


@router.delete("/event-subscriptions/{sub_id}", status_code=204)
def delete_subscription(sub_id: uuid.UUID, request: Request, db: DB, user: Manager):
    sub = db.get(EventSubscription, sub_id)
    if not sub:
        raise HTTPException(404, "Subscription not found")
    audit(db, "event_subscription.delete", user=user, resource_type="event_subscription", resource_id=sub.id, ip=client_ip(request))
    db.delete(sub)
    db.commit()


# --- schedules ----------------------------------------------------------------------------------


class ScheduleIn(BaseModel):
    name: str = Field(..., min_length=2, max_length=200)
    cron: str = Field(..., min_length=9, max_length=100)
    timezone: str = Field("UTC", max_length=64)
    target_type: str = Field(..., pattern="^(workflow|agent|report)$")
    target_id: Optional[uuid.UUID] = None
    payload: dict[str, Any] = Field(default_factory=dict)
    enabled: bool = True


def _sched_dict(s: Schedule, db) -> dict:
    from app.models import Agent

    target_name = None
    if s.target_type == "workflow" and s.target_id:
        wf = db.get(Workflow, s.target_id)
        target_name = wf.name if wf else None
    elif s.target_type == "agent" and s.target_id:
        ag = db.get(Agent, s.target_id)
        target_name = ag.name if ag else None
    elif s.target_type == "report":
        target_name = "Business report"
    return {
        "id": str(s.id), "name": s.name, "cron": s.cron, "timezone": s.timezone, "target_type": s.target_type,
        "target_id": str(s.target_id) if s.target_id else None, "target_name": target_name, "payload": s.payload, "enabled": s.enabled,
        "last_run_at": s.last_run_at, "next_run_at": s.next_run_at, "last_status": s.last_status, "last_error": s.last_error,
    }


def _validate_schedule(body: ScheduleIn, db) -> None:
    from app.models import Agent

    try:
        schedule_svc.validate_cron(body.cron, body.timezone)
    except Exception as exc:
        raise HTTPException(422, f"Invalid schedule: {exc}")
    if body.target_type == "workflow" and not (body.target_id and db.get(Workflow, body.target_id)):
        raise HTTPException(422, "Unknown workflow")
    if body.target_type == "agent":
        agent = db.get(Agent, body.target_id) if body.target_id else None
        if not agent or agent.template in ("email", "document"):
            raise HTTPException(422, "Unknown agent or agent cannot be scheduled")


@router.get("/schedules")
def list_schedules(db: DB, _: CurrentUser):
    return [_sched_dict(s, db) for s in db.scalars(select(Schedule).order_by(Schedule.name))]


@router.post("/schedules", status_code=201)
def create_schedule(body: ScheduleIn, request: Request, db: DB, user: Manager):
    _validate_schedule(body, db)
    s = Schedule(**body.model_dump(), next_run_at=schedule_svc.next_run(body.cron, body.timezone) if body.enabled else None)
    db.add(s)
    db.flush()
    audit(db, "schedule.create", user=user, resource_type="schedule", resource_id=s.id, details=body.model_dump(mode="json"), ip=client_ip(request))
    db.commit()
    return _sched_dict(s, db)


@router.put("/schedules/{schedule_id}")
def update_schedule(schedule_id: uuid.UUID, body: ScheduleIn, request: Request, db: DB, user: Manager):
    s = db.get(Schedule, schedule_id)
    if not s:
        raise HTTPException(404, "Schedule not found")
    _validate_schedule(body, db)
    for k, v in body.model_dump().items():
        setattr(s, k, v)
    s.next_run_at = schedule_svc.next_run(s.cron, s.timezone) if s.enabled else None
    audit(db, "schedule.update", user=user, resource_type="schedule", resource_id=s.id, details=body.model_dump(mode="json"), ip=client_ip(request))
    db.commit()
    return _sched_dict(s, db)


@router.delete("/schedules/{schedule_id}", status_code=204)
def delete_schedule(schedule_id: uuid.UUID, request: Request, db: DB, user: Manager):
    s = db.get(Schedule, schedule_id)
    if not s:
        raise HTTPException(404, "Schedule not found")
    audit(db, "schedule.delete", user=user, resource_type="schedule", resource_id=s.id, ip=client_ip(request))
    db.delete(s)
    db.commit()


@router.post("/schedules/{schedule_id}/run", status_code=202)
def run_now(schedule_id: uuid.UUID, request: Request, db: DB, user: Operator):
    s = db.get(Schedule, schedule_id)
    if not s:
        raise HTTPException(404, "Schedule not found")
    try:
        detail = schedule_svc.run_schedule(db, s)
        s.last_status, s.last_error = "success", None
    except Exception as exc:
        s.last_status, s.last_error = "error", str(exc)[:2000]
        detail = None
    from app.db.base import utcnow

    s.last_run_at = utcnow()
    audit(db, "schedule.run", user=user, resource_type="schedule", resource_id=s.id, ip=client_ip(request))
    db.commit()
    if detail is None:
        raise HTTPException(502, s.last_error)
    return {"detail": detail}
