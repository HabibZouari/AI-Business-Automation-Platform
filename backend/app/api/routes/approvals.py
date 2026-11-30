"""Human Approval Center: pending requests, decisions, history and rules."""
import uuid
from typing import Any, Optional

from fastapi import APIRouter, HTTPException, Query, Request
from pydantic import BaseModel, Field
from sqlalchemy import func, select

from app.api.deps import DB, Admin, CurrentUser
from app.core.rate_limit import client_ip
from app.models import AgentRun, Approval, ApprovalRule, User
from app.services import approvals as svc
from app.services.audit import audit

router = APIRouter(tags=["approvals"])


class DecisionIn(BaseModel):
    approved: bool
    note: str = Field("", max_length=2000)


class Condition(BaseModel):
    field: str = Field(..., min_length=1, max_length=80)
    op: str = Field(..., pattern="^(eq|neq|gt|gte|lt|lte|in|not_in|contains|exists)$")
    value: Any = None


class RuleIn(BaseModel):
    name: str = Field(..., min_length=3, max_length=200)
    description: str = Field("", max_length=2000)
    action_type: str = Field(..., max_length=60)
    conditions: list[Condition] = Field(default_factory=list)
    required_role: str = Field("manager", pattern="^(operator|manager|admin)$")
    enabled: bool = True
    priority: int = Field(100, ge=0, le=10000)
    expires_hours: int = Field(72, ge=1, le=24 * 30)


def _approval_dict(a: Approval, users: dict) -> dict:
    return {
        "id": str(a.id),
        "action_type": a.action_type,
        "title": a.title,
        "summary": a.summary,
        "reasoning": a.reasoning,
        "payload": a.payload,
        "source_refs": a.source_refs,
        "risk_level": a.risk_level,
        "status": a.status,
        "required_role": a.required_role,
        "rule_id": str(a.rule_id) if a.rule_id else None,
        "agent_run_id": str(a.agent_run_id) if a.agent_run_id else None,
        "document_id": str(a.document_id) if a.document_id else None,
        "requested_by": a.requested_by,
        "decided_by": users.get(a.decided_by),
        "decided_at": a.decided_at,
        "decision_note": a.decision_note,
        "expires_at": a.expires_at,
        "execution_status": a.execution_status,
        "execution_result": a.execution_result,
        "created_at": a.created_at,
    }


def _users(db, ids) -> dict:
    ids = {i for i in ids if i}
    if not ids:
        return {}
    return {u.id: {"id": str(u.id), "name": u.full_name, "email": u.email} for u in db.scalars(select(User).where(User.id.in_(ids)))}


@router.get("/approvals")
def list_approvals(
    db: DB,
    _: CurrentUser,
    status: Optional[str] = None,
    action_type: Optional[str] = None,
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
):
    stmt = select(Approval)
    if status:
        stmt = stmt.where(Approval.status == status)
    if action_type:
        stmt = stmt.where(Approval.action_type == action_type)
    total = db.scalar(select(func.count()).select_from(stmt.subquery()))
    rows = db.scalars(stmt.order_by(Approval.created_at.desc()).limit(limit).offset(offset)).all()
    users = _users(db, [r.decided_by for r in rows])
    counts = dict(db.execute(select(Approval.status, func.count()).group_by(Approval.status)).all())
    return {"items": [_approval_dict(r, users) for r in rows], "total": total, "limit": limit, "offset": offset, "counts": counts}


@router.get("/approvals/{approval_id}")
def get_approval(approval_id: uuid.UUID, db: DB, _: CurrentUser):
    a = db.get(Approval, approval_id)
    if not a:
        raise HTTPException(404, "Approval not found")
    out = _approval_dict(a, _users(db, [a.decided_by]))
    if a.agent_run_id:
        run = db.get(AgentRun, a.agent_run_id)
        if run:
            out["run"] = {"id": str(run.id), "status": run.status, "agent": run.agent.name, "input": run.input}
    if a.rule_id:
        rule = db.get(ApprovalRule, a.rule_id)
        out["rule"] = {"id": str(rule.id), "name": rule.name, "description": rule.description} if rule else None
    return out


@router.post("/approvals/{approval_id}/decide")
def decide(approval_id: uuid.UUID, body: DecisionIn, request: Request, db: DB, user: CurrentUser):
    a = db.get(Approval, approval_id, with_for_update=True)
    if not a:
        raise HTTPException(404, "Approval not found")
    try:
        svc.decide(db, a, user, body.approved, body.note)
    except svc.ApprovalError as exc:
        db.commit()  # persists an 'expired' transition if that was the reason
        raise HTTPException(409 if "already" in str(exc) or "expired" in str(exc) else 403, str(exc))
    audit(db, "approval.approve" if body.approved else "approval.reject", user=user, resource_type="approval", resource_id=a.id, details={"title": a.title, "note": body.note}, ip=client_ip(request))
    db.commit()
    return _approval_dict(a, _users(db, [a.decided_by]))


# --- rules ----------------------------------------------------------------------------------


def _rule_dict(r: ApprovalRule) -> dict:
    return {
        "id": str(r.id),
        "name": r.name,
        "description": r.description,
        "action_type": r.action_type,
        "conditions": r.conditions,
        "required_role": r.required_role,
        "enabled": r.enabled,
        "priority": r.priority,
        "expires_hours": r.expires_hours,
        "created_at": r.created_at,
    }


@router.get("/approval-rules")
def list_rules(db: DB, _: CurrentUser):
    return {"rules": [_rule_dict(r) for r in db.scalars(select(ApprovalRule).order_by(ApprovalRule.priority))], "action_types": svc.ACTION_TYPES}


@router.post("/approval-rules", status_code=201)
def create_rule(body: RuleIn, request: Request, db: DB, user: Admin):
    rule = ApprovalRule(**{**body.model_dump(), "conditions": [c.model_dump() for c in body.conditions]})
    db.add(rule)
    db.flush()
    audit(db, "approval_rule.create", user=user, resource_type="approval_rule", resource_id=rule.id, details=body.model_dump(), ip=client_ip(request))
    db.commit()
    return _rule_dict(rule)


@router.put("/approval-rules/{rule_id}")
def update_rule(rule_id: uuid.UUID, body: RuleIn, request: Request, db: DB, user: Admin):
    rule = db.get(ApprovalRule, rule_id)
    if not rule:
        raise HTTPException(404, "Rule not found")
    for k, v in body.model_dump().items():
        setattr(rule, k, v)
    rule.conditions = [c.model_dump() for c in body.conditions]
    audit(db, "approval_rule.update", user=user, resource_type="approval_rule", resource_id=rule.id, details=body.model_dump(), ip=client_ip(request))
    db.commit()
    return _rule_dict(rule)


@router.delete("/approval-rules/{rule_id}", status_code=204)
def delete_rule(rule_id: uuid.UUID, request: Request, db: DB, user: Admin):
    rule = db.get(ApprovalRule, rule_id)
    if not rule:
        raise HTTPException(404, "Rule not found")
    audit(db, "approval_rule.delete", user=user, resource_type="approval_rule", resource_id=rule.id, details={"name": rule.name}, ip=client_ip(request))
    db.delete(rule)
    db.commit()
