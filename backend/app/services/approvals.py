"""Human approval system: configurable rules, policy evaluation, requests and decisions.

Rules are evaluated server-side for every sensitive action, whether it originates from an
agent tool, an n8n workflow or the API. A matching rule turns the action into an approval
request; nothing is executed until a user with the required role approves it.
"""
import logging
import uuid
from datetime import timedelta
from typing import Any, Optional

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.security import role_at_least
from app.db.base import utcnow
from app.db.hooks import on_commit
from app.models import Approval, ApprovalRule, User
from app.services import realtime
from app.services.events import emit_event
from app.services.notifications import notify

log = logging.getLogger(__name__)

ACTION_TYPES = {
    "send_email": "Send an email to a recipient",
    "trigger_workflow": "Trigger an n8n workflow",
    "approve_document": "Approve a processed document (e.g. a financial document)",
    "update_record": "Update a business record",
    "call_external_api": "Call an external API integration",
}

DEFAULT_RULES = [
    {
        "name": "External emails require approval",
        "description": "Any email sent by an agent to a recipient outside the internal domains.",
        "action_type": "send_email",
        "conditions": [{"field": "is_external", "op": "eq", "value": True}],
        "required_role": "manager",
        "priority": 10,
    },
    {
        "name": "High-impact workflows require approval",
        "description": "Triggering a workflow marked as high risk.",
        "action_type": "trigger_workflow",
        "conditions": [{"field": "workflow_risk", "op": "eq", "value": "high"}],
        "required_role": "manager",
        "priority": 20,
    },
    {
        "name": "Financial documents require approval",
        "description": "Invoices, receipts and purchase orders must be approved by a manager.",
        "action_type": "approve_document",
        "conditions": [{"field": "doc_type", "op": "in", "value": ["invoice", "receipt", "purchase_order"]}],
        "required_role": "manager",
        "priority": 30,
    },
    {
        "name": "Sensitive record updates require approval",
        "description": "Agent changes to document records (status changes).",
        "action_type": "update_record",
        "conditions": [{"field": "record_type", "op": "in", "value": ["document"]}],
        "required_role": "manager",
        "priority": 40,
    },
    {
        "name": "Write calls to external APIs require approval",
        "description": "Non-GET requests made by agents through API integrations.",
        "action_type": "call_external_api",
        "conditions": [{"field": "method", "op": "neq", "value": "GET"}],
        "required_role": "manager",
        "priority": 50,
    },
]

OPS = {
    "eq": lambda a, b: a == b,
    "neq": lambda a, b: a != b,
    "gt": lambda a, b: a is not None and float(a) > float(b),
    "gte": lambda a, b: a is not None and float(a) >= float(b),
    "lt": lambda a, b: a is not None and float(a) < float(b),
    "lte": lambda a, b: a is not None and float(a) <= float(b),
    "in": lambda a, b: a in (b or []),
    "not_in": lambda a, b: a not in (b or []),
    "contains": lambda a, b: a is not None and str(b).lower() in str(a).lower(),
    "exists": lambda a, b: (a is not None) == bool(b),
}


def seed_rules(db: Session) -> None:
    if db.scalar(select(ApprovalRule).limit(1)) is not None:
        return
    for rule in DEFAULT_RULES:
        db.add(ApprovalRule(**rule))


def _condition_matches(cond: dict, params: dict) -> bool:
    op = OPS.get(cond.get("op", "eq"))
    if op is None:
        return False
    try:
        return bool(op(params.get(cond.get("field")), cond.get("value")))
    except (TypeError, ValueError):
        return False


def evaluate(db: Session, action_type: str, params: dict[str, Any]) -> Optional[ApprovalRule]:
    """Returns the highest-priority enabled rule matching the action, or None."""
    rules = db.scalars(
        select(ApprovalRule)
        .where(ApprovalRule.enabled.is_(True), ApprovalRule.action_type.in_([action_type, "*"]))
        .order_by(ApprovalRule.priority)
    ).all()
    for rule in rules:
        if all(_condition_matches(c, params) for c in (rule.conditions or [])):
            return rule
    return None


def create_approval(
    db: Session,
    *,
    action_type: str,
    title: str,
    summary: str,
    reasoning: str,
    payload: dict,
    source_refs: list[dict] | None = None,
    rule: Optional[ApprovalRule] = None,
    risk_level: str = "medium",
    agent_run_id: Optional[uuid.UUID] = None,
    tool_call_id: Optional[str] = None,
    document_id: Optional[uuid.UUID] = None,
    requested_by: str = "system",
) -> Approval:
    approval = Approval(
        action_type=action_type,
        title=title[:300],
        summary=summary,
        reasoning=reasoning,
        payload=payload,
        source_refs=source_refs or [],
        risk_level=risk_level,
        required_role=rule.required_role if rule else "manager",
        rule_id=rule.id if rule else None,
        agent_run_id=agent_run_id,
        tool_call_id=tool_call_id,
        document_id=document_id,
        requested_by=requested_by,
        expires_at=utcnow() + timedelta(hours=rule.expires_hours if rule else 72),
    )
    db.add(approval)
    db.flush()
    emit_event(db, "approval.requested", {"approval_id": str(approval.id), "action_type": action_type, "title": approval.title, "requested_by": requested_by})
    notify(db, f"Approval needed: {approval.title}", summary[:500], severity="warning", link=f"/approvals/{approval.id}", source="approvals")
    return approval


def get_or_create_for_tool_call(db: Session, run_id: uuid.UUID, tool_call_id: str, **kwargs) -> Approval:
    existing = db.scalar(select(Approval).where(Approval.agent_run_id == run_id, Approval.tool_call_id == tool_call_id))
    if existing:
        return existing
    return create_approval(db, agent_run_id=run_id, tool_call_id=tool_call_id, **kwargs)


class ApprovalError(Exception):
    pass


def decide(db: Session, approval: Approval, user: User, approved: bool, note: str = "") -> Approval:
    if approval.status != "pending":
        raise ApprovalError(f"Approval is already {approval.status}")
    if approval.expires_at and approval.expires_at < utcnow():
        approval.status = "expired"
        raise ApprovalError("Approval has expired")
    if not role_at_least(user.role, approval.required_role):
        raise ApprovalError(f"Requires role '{approval.required_role}' or higher")
    approval.status = "approved" if approved else "rejected"
    approval.decided_by = user.id
    approval.decided_at = utcnow()
    approval.decision_note = note or None
    emit_event(db, "approval.decided", {"approval_id": str(approval.id), "status": approval.status, "action_type": approval.action_type})
    approval_id = approval.id
    run_id = approval.agent_run_id

    def _after():
        realtime.publish("approval", {"id": str(approval_id), "status": "approved" if approved else "rejected"})
        from app.workers.tasks import execute_approved_action, resume_agent_run

        if run_id:
            # Agent-originated: resume the paused LangGraph run from its checkpoint.
            resume_agent_run.delay(str(run_id), str(approval_id))
        else:
            execute_approved_action.delay(str(approval_id))

    on_commit(db, _after)
    return approval


def expire_stale(db: Session) -> int:
    now = utcnow()
    stale = db.scalars(select(Approval).where(Approval.status == "pending", Approval.expires_at < now)).all()
    for a in stale:
        a.status = "expired"
        a.decided_at = now
        if a.agent_run_id:
            from app.workers.tasks import resume_agent_run

            run_id, approval_id = a.agent_run_id, a.id
            on_commit(db, lambda r=run_id, ap=approval_id: resume_agent_run.delay(str(r), str(ap)))
    return len(stale)
