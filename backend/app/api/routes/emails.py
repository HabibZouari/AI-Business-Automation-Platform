"""Inbox: emails received through n8n and analysed by the Email Agent."""
import uuid
from typing import Optional

from fastapi import APIRouter, HTTPException, Query, Request
from pydantic import BaseModel, EmailStr, Field
from sqlalchemy import func, or_, select

from app.agents import runtime
from app.api.deps import DB, CurrentUser, Operator
from app.core.rate_limit import client_ip
from app.models import Agent, AgentRun, Approval, EmailMessage, Task
from app.services.audit import audit
from app.services.workflows import WorkflowError, find_pack_workflow, trigger_workflow

router = APIRouter(prefix="/emails", tags=["emails"])


def _email_dict(e: EmailMessage, full: bool = False) -> dict:
    d = {
        "id": str(e.id),
        "from_address": e.from_address,
        "from_name": e.from_name,
        "to_address": e.to_address,
        "subject": e.subject,
        "received_at": e.received_at,
        "status": e.status,
        "category": e.category,
        "priority": e.priority,
        "sentiment": e.sentiment,
        "summary": e.summary,
        "requires_response": e.requires_response,
        "confidence": e.confidence,
        "agent_run_id": str(e.agent_run_id) if e.agent_run_id else None,
        "source": e.source,
        "has_draft": bool(e.suggested_reply),
    }
    if full:
        d.update({"body": e.body, "entities": e.entities, "suggested_reply": e.suggested_reply, "message_id": e.message_id, "n8n_execution_id": e.n8n_execution_id, "analyzed_at": e.analyzed_at})
    return d


@router.get("")
def list_emails(
    db: DB,
    _: CurrentUser,
    q: Optional[str] = None,
    category: Optional[str] = None,
    priority: Optional[str] = None,
    status: Optional[str] = None,
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
):
    stmt = select(EmailMessage)
    if q:
        like = f"%{q}%"
        stmt = stmt.where(or_(EmailMessage.subject.ilike(like), EmailMessage.from_address.ilike(like), EmailMessage.summary.ilike(like)))
    if category:
        stmt = stmt.where(EmailMessage.category == category)
    if priority:
        stmt = stmt.where(EmailMessage.priority == priority)
    if status:
        stmt = stmt.where(EmailMessage.status == status)
    total = db.scalar(select(func.count()).select_from(stmt.subquery()))
    rows = db.scalars(stmt.order_by(EmailMessage.received_at.desc()).limit(limit).offset(offset)).all()
    return {"items": [_email_dict(e) for e in rows], "total": total, "limit": limit, "offset": offset}


@router.get("/{email_id}")
def get_email(email_id: uuid.UUID, db: DB, _: CurrentUser):
    e = db.get(EmailMessage, email_id)
    if not e:
        raise HTTPException(404, "Email not found")
    out = _email_dict(e, full=True)
    out["tasks"] = [{"id": str(t.id), "title": t.title, "status": t.status, "priority": t.priority} for t in db.scalars(select(Task).where(Task.email_id == e.id))]
    if e.agent_run_id:
        run = db.get(AgentRun, e.agent_run_id)
        out["run"] = {"id": str(run.id), "status": run.status, "error": run.error, "verified_actions": (run.output or {}).get("verified_actions", [])} if run else None
        out["approvals"] = [{"id": str(a.id), "title": a.title, "status": a.status} for a in db.scalars(select(Approval).where(Approval.agent_run_id == e.agent_run_id))]
    return out


class TestEmailIn(BaseModel):
    from_address: EmailStr = Field(..., alias="from")
    from_name: Optional[str] = Field(None, max_length=200)
    subject: str = Field(..., min_length=1, max_length=500)
    body: str = Field(..., min_length=1, max_length=20000)


@router.post("/test", status_code=202)
def send_test_email(body: TestEmailIn, request: Request, db: DB, user: Operator):
    """Delivers a test email to the n8n intake webhook, exactly like an email provider would."""
    wf = find_pack_workflow(db, "email_intake")
    if wf is None or not wf.active:
        raise HTTPException(409, "The 'Nexus · Inbound Email Intake' workflow is not installed/active in n8n. Install the workflow pack first.")
    payload = {"from": body.from_address, "from_name": body.from_name, "to": "inbox@nexus.example.com", "subject": body.subject, "text": body.body, "provider": "nexus-test"}
    try:
        execution = trigger_workflow(db, wf, payload, source="nexus", user_id=user.id)
    except WorkflowError as exc:
        db.commit()
        raise HTTPException(502, str(exc))
    audit(db, "email.test_sent", user=user, details={"subject": body.subject}, ip=client_ip(request))
    db.commit()
    return {"accepted": True, "workflow_execution_id": str(execution.id), "n8n_execution_id": execution.n8n_execution_id}


@router.post("/{email_id}/reprocess", status_code=202)
def reprocess(email_id: uuid.UUID, request: Request, db: DB, user: Operator):
    e = db.get(EmailMessage, email_id)
    if not e:
        raise HTTPException(404, "Email not found")
    agent = db.scalar(select(Agent).where(Agent.slug == "email-agent"))
    if not agent or not agent.enabled:
        raise HTTPException(409, "The Email Agent is disabled")
    run = runtime.start_run(db, agent, {"email_id": str(e.id)}, trigger="manual", user_id=user.id)
    e.agent_run_id = run.id
    e.status = "received"
    audit(db, "email.reprocess", user=user, resource_type="email", resource_id=e.id, ip=client_ip(request))
    db.commit()
    return {"run_id": str(run.id)}
