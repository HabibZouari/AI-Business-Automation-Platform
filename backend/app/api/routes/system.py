"""Tasks, notifications, settings and audit log."""
import uuid
from datetime import datetime
from typing import Any, Optional

from fastapi import APIRouter, HTTPException, Query, Request
from pydantic import BaseModel, EmailStr, Field, field_validator
from sqlalchemy import case, func, or_, select, update

from app.api.deps import DB, Admin, CurrentUser, Operator
from app.core.rate_limit import client_ip
from app.db.base import utcnow
from app.models import AuditLog, Notification, Task, User
from app.services.app_settings import get_setting, set_setting
from app.services.audit import audit
from app.services.bootstrap import DEFAULT_SETTINGS
from app.services.events import emit_event

router = APIRouter(tags=["system"])


# --- tasks --------------------------------------------------------------------------------------


class TaskIn(BaseModel):
    title: str = Field(..., min_length=3, max_length=300)
    description: str = Field("", max_length=4000)
    priority: str = Field("medium", pattern="^(low|medium|high|urgent)$")
    status: str = Field("open", pattern="^(open|in_progress|done|cancelled)$")
    due_date: Optional[datetime] = None
    assignee_id: Optional[uuid.UUID] = None


class TaskPatch(BaseModel):
    title: Optional[str] = Field(None, min_length=3, max_length=300)
    description: Optional[str] = Field(None, max_length=4000)
    priority: Optional[str] = Field(None, pattern="^(low|medium|high|urgent)$")
    status: Optional[str] = Field(None, pattern="^(open|in_progress|done|cancelled)$")
    due_date: Optional[datetime] = None
    assignee_id: Optional[uuid.UUID] = None


def _task_dict(t: Task, users: dict) -> dict:
    return {
        "id": str(t.id), "title": t.title, "description": t.description, "status": t.status, "priority": t.priority,
        "due_date": t.due_date, "source": t.source, "agent_run_id": str(t.agent_run_id) if t.agent_run_id else None,
        "email_id": str(t.email_id) if t.email_id else None, "assignee": users.get(t.assignee_id), "created_at": t.created_at, "completed_at": t.completed_at,
    }


def _users(db) -> dict:
    return {u.id: {"id": str(u.id), "name": u.full_name} for u in db.scalars(select(User))}


@router.get("/tasks")
def list_tasks(db: DB, _: CurrentUser, status: Optional[str] = None, priority: Optional[str] = None, source: Optional[str] = None, limit: int = Query(100, ge=1, le=500)):
    stmt = select(Task)
    if status:
        stmt = stmt.where(Task.status.in_(status.split(",")))
    if priority:
        stmt = stmt.where(Task.priority == priority)
    if source:
        stmt = stmt.where(Task.source == source)
    order = case({"urgent": 0, "high": 1, "medium": 2, "low": 3}, value=Task.priority, else_=4)
    rows = db.scalars(stmt.order_by(Task.status == "done", order, Task.created_at.desc()).limit(limit)).all()
    users = _users(db)
    counts = dict(db.execute(select(Task.status, func.count()).group_by(Task.status)).all())
    return {"items": [_task_dict(t, users) for t in rows], "counts": counts}


@router.post("/tasks", status_code=201)
def create_task(body: TaskIn, request: Request, db: DB, user: Operator):
    task = Task(**body.model_dump(), source="manual")
    if task.status == "done":
        task.completed_at = utcnow()
    db.add(task)
    db.flush()
    emit_event(db, "task.created", {"task_id": str(task.id), "title": task.title, "priority": task.priority, "by": user.email})
    audit(db, "task.create", user=user, resource_type="task", resource_id=task.id, ip=client_ip(request))
    db.commit()
    return _task_dict(task, _users(db))


@router.patch("/tasks/{task_id}")
def update_task(task_id: uuid.UUID, body: TaskPatch, db: DB, user: Operator):
    task = db.get(Task, task_id)
    if not task:
        raise HTTPException(404, "Task not found")
    changes = body.model_dump(exclude_unset=True)
    for k, v in changes.items():
        setattr(task, k, v)
    if "status" in changes:
        task.completed_at = utcnow() if task.status == "done" else None
    db.commit()
    return _task_dict(task, _users(db))


@router.delete("/tasks/{task_id}", status_code=204)
def delete_task(task_id: uuid.UUID, db: DB, user: Operator):
    task = db.get(Task, task_id)
    if not task:
        raise HTTPException(404, "Task not found")
    db.delete(task)
    db.commit()


# --- notifications --------------------------------------------------------------------------------


@router.get("/notifications")
def list_notifications(db: DB, user: CurrentUser, unread: bool = False, limit: int = Query(30, ge=1, le=200)):
    stmt = select(Notification).where(or_(Notification.user_id.is_(None), Notification.user_id == user.id))
    if unread:
        stmt = stmt.where(Notification.read_at.is_(None))
    rows = db.scalars(stmt.order_by(Notification.created_at.desc()).limit(limit)).all()
    unread_count = db.scalar(select(func.count()).select_from(Notification).where(or_(Notification.user_id.is_(None), Notification.user_id == user.id), Notification.read_at.is_(None)))
    return {
        "items": [{"id": str(n.id), "title": n.title, "body": n.body, "severity": n.severity, "link": n.link, "source": n.source, "read": n.read_at is not None, "created_at": n.created_at} for n in rows],
        "unread": unread_count,
    }


class ReadIn(BaseModel):
    ids: Optional[list[uuid.UUID]] = None  # None = all


@router.post("/notifications/read", status_code=204)
def mark_read(body: ReadIn, db: DB, user: CurrentUser):
    stmt = update(Notification).where(or_(Notification.user_id.is_(None), Notification.user_id == user.id), Notification.read_at.is_(None))
    if body.ids:
        stmt = stmt.where(Notification.id.in_(body.ids))
    db.execute(stmt.values(read_at=utcnow()))
    db.commit()


# --- settings -------------------------------------------------------------------------------------


class Baselines(BaseModel):
    email_processed: float = Field(..., ge=0, le=600)
    document_processed: float = Field(..., ge=0, le=600)
    report_generated: float = Field(..., ge=0, le=6000)
    workflow_execution: float = Field(..., ge=0, le=600)
    task_created: float = Field(..., ge=0, le=600)


class Domains(BaseModel):
    domains: list[str] = Field(default_factory=list, max_length=50)

    @field_validator("domains")
    @classmethod
    def _clean(cls, v):
        out = []
        for d in v:
            d = d.strip().lower().lstrip("@")
            if d and ("." not in d or " " in d):
                raise ValueError(f"invalid domain {d!r}")
            if d:
                out.append(d)
        return out


class Recipients(BaseModel):
    emails: list[EmailStr] = Field(default_factory=list, max_length=20)


class Anomaly(BaseModel):
    z_threshold: float = Field(2.5, ge=1, le=10)
    min_points: int = Field(7, ge=3, le=90)
    lookback_days: int = Field(30, ge=7, le=365)


SETTING_MODELS = {"time_saved_baselines": Baselines, "internal_email_domains": Domains, "notification_recipients": Recipients, "anomaly_detection": Anomaly}


@router.get("/settings")
def get_settings(db: DB, _: CurrentUser):
    return {k: get_setting(db, k) for k in DEFAULT_SETTINGS}


@router.put("/settings/{key}")
def put_setting(key: str, body: dict[str, Any], request: Request, db: DB, user: Admin):
    model = SETTING_MODELS.get(key)
    if model is None:
        raise HTTPException(404, "Unknown setting")
    try:
        value = model.model_validate(body).model_dump(mode="json")
    except Exception as exc:
        raise HTTPException(422, str(exc))
    set_setting(db, key, value)
    audit(db, "settings.update", user=user, resource_type="setting", resource_id=key, details=value, ip=client_ip(request))
    db.commit()
    return value


# --- audit log ------------------------------------------------------------------------------------


@router.get("/audit-logs")
def audit_logs(
    db: DB,
    _: Admin,
    action: Optional[str] = None,
    actor: Optional[str] = None,
    resource_type: Optional[str] = None,
    limit: int = Query(100, ge=1, le=500),
    offset: int = Query(0, ge=0),
):
    stmt = select(AuditLog)
    if action:
        stmt = stmt.where(AuditLog.action.ilike(f"{action}%"))
    if actor:
        stmt = stmt.where(AuditLog.actor_label.ilike(f"%{actor}%"))
    if resource_type:
        stmt = stmt.where(AuditLog.resource_type == resource_type)
    total = db.scalar(select(func.count()).select_from(stmt.subquery()))
    rows = db.scalars(stmt.order_by(AuditLog.created_at.desc()).limit(limit).offset(offset)).all()
    return {
        "items": [
            {"id": str(a.id), "created_at": a.created_at, "actor_type": a.actor_type, "actor": a.actor_label, "action": a.action, "resource_type": a.resource_type, "resource_id": a.resource_id, "details": a.details, "ip": a.ip}
            for a in rows
        ],
        "total": total,
    }
