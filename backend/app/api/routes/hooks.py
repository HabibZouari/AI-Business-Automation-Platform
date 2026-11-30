"""Inbound endpoints called by n8n workflows.

Authenticated with the shared webhook secret header (or an HMAC signature) — never with
user tokens — and rate limited separately. Payloads are validated and treated as untrusted.
"""
import re
import uuid
from datetime import datetime, timedelta, timezone
from html import unescape
from typing import Any, Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import select

from app.agents import runtime
from app.api.deps import DB, verify_n8n_webhook
from app.core.rate_limit import rate_limit
from app.db.base import utcnow
from app.models import Agent, Document, EmailMessage
from app.services import approvals as approval_svc
from app.services import metrics, reports
from app.services.audit import audit
from app.services.events import emit_event
from app.services.notifications import notify
from app.services.workflows import WorkflowError, record_execution_event

router = APIRouter(prefix="/hooks/n8n", tags=["n8n hooks"], dependencies=[Depends(verify_n8n_webhook), Depends(rate_limit("hooks", 600))])


def _html_to_text(html: str) -> str:
    text = re.sub(r"(?is)<(script|style).*?</\1>", " ", html)
    text = re.sub(r"(?i)<br\s*/?>|</p>|</div>|</li>", "\n", text)
    text = re.sub(r"<[^>]+>", " ", text)
    return re.sub(r"[ \t]+", " ", unescape(text)).strip()


class InboundEmail(BaseModel):
    message_id: Optional[str] = Field(None, max_length=500)
    from_: str = Field(..., alias="from", min_length=3, max_length=320)
    from_name: Optional[str] = Field(None, max_length=200)
    to: Optional[Any] = None
    subject: str = Field("", max_length=1000)
    text: Optional[str] = Field(None, max_length=500_000)
    html: Optional[str] = Field(None, max_length=1_000_000)
    date: Optional[str] = None
    provider: Optional[str] = Field(None, max_length=40)
    resume_url: Optional[str] = Field(None, max_length=1000)
    n8n_execution_id: Optional[str] = Field(None, max_length=64)


def _parse_date(value: Optional[str]) -> datetime:
    if value:
        try:
            from email.utils import parsedate_to_datetime

            return parsedate_to_datetime(value)
        except (TypeError, ValueError):
            try:
                dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
                return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
            except ValueError:
                pass
    return utcnow()


@router.post("/emails", status_code=202)
def inbound_email(body: InboundEmail, db: DB):
    """Stores an inbound email and starts the Email Agent. The n8n execution waits on resume_url."""
    if "@" not in body.from_:
        raise HTTPException(422, "Invalid sender address")
    if body.message_id:
        existing = db.scalar(select(EmailMessage).where(EmailMessage.message_id == body.message_id))
        if existing:
            return {"email_id": str(existing.id), "duplicate": True, "run_id": str(existing.agent_run_id) if existing.agent_run_id else None}
    to = ", ".join(body.to) if isinstance(body.to, list) else (str(body.to) if body.to else None)
    text = body.text or (_html_to_text(body.html) if body.html else "")
    email = EmailMessage(
        message_id=body.message_id,
        from_address=body.from_.strip().lower(),
        from_name=body.from_name,
        to_address=to[:1000] if to else None,
        subject=body.subject,
        body=text,
        received_at=_parse_date(body.date),
        source=body.provider or "n8n",
        status="received",
        n8n_execution_id=body.n8n_execution_id,
    )
    db.add(email)
    db.flush()
    emit_event(db, "email.received", {"email_id": str(email.id), "from": email.from_address, "subject": email.subject})
    agent = db.scalar(select(Agent).where(Agent.slug == "email-agent"))
    run_id = None
    if agent and agent.enabled:
        run = runtime.start_run(db, agent, {"email_id": str(email.id)}, trigger="n8n", callback_url=body.resume_url)
        email.agent_run_id = run.id
        run_id = str(run.id)
    else:
        email.status = "received"
    audit(db, "email.received", actor_type="n8n", actor_label="n8n", resource_type="email", resource_id=email.id, details={"from": email.from_address})
    db.commit()
    return {"email_id": str(email.id), "run_id": run_id, "agent_enabled": bool(agent and agent.enabled)}


class ExecutionEvent(BaseModel):
    status: str = Field(..., pattern="^(success|error|failed)$")
    n8n_execution_id: str = Field(..., min_length=1, max_length=64)
    n8n_workflow_id: Optional[str] = Field(None, max_length=64)
    workflow_name: Optional[str] = Field(None, max_length=300)
    error_message: Optional[str] = Field(None, max_length=10000)
    last_node: Optional[str] = Field(None, max_length=200)
    result: Optional[dict] = None


@router.post("/execution-events")
def execution_event(body: ExecutionEvent, db: DB):
    try:
        row = record_execution_event(db, body.model_dump())
    except WorkflowError as exc:
        raise HTTPException(422, str(exc))
    db.commit()
    return {"execution_id": str(row.id), "status": row.status}


SNAPSHOT_METRICS = [
    "emails_received", "emails_urgent", "documents_processed", "documents_with_issues", "invoice_value_processed",
    "workflow_executions", "workflow_executions_failed", "workflow_success_rate", "agent_runs", "agent_success_rate",
    "approvals_requested", "avg_approval_hours", "tasks_created", "tasks_completed", "time_saved_minutes",
]


@router.get("/metrics")
def metrics_snapshot(db: DB, days: int = Query(7, ge=1, le=366)):
    """Data collection step for scheduled reports: current vs previous period."""
    end = utcnow()
    start = end - timedelta(days=days)
    return {
        "period": {"days": days, "start": start.isoformat(), "end": end.isoformat()},
        "current": {k: metrics.compute(db, k, start, end) for k in SNAPSHOT_METRICS},
        "previous": {k: metrics.compute(db, k, start - timedelta(days=days), start)["value"] for k in SNAPSHOT_METRICS},
    }


class ReportRequest(BaseModel):
    period_days: int = Field(7, ge=1, le=366)
    metrics: Optional[dict] = None
    resume_url: Optional[str] = Field(None, max_length=1000)
    n8n_execution_id: Optional[str] = None


@router.post("/reports", status_code=202)
def generate_report(body: ReportRequest, db: DB):
    end = utcnow()
    try:
        report = reports.create_report(db, end - timedelta(days=body.period_days), end, source="n8n", callback_url=body.resume_url)
    except ValueError as exc:
        raise HTTPException(400, str(exc))
    db.commit()
    return {"report_id": str(report.id), "status": report.status, "agent_run_id": str(report.agent_run_id) if report.agent_run_id else None}


class EventAnalysisRequest(BaseModel):
    event: dict
    resume_url: Optional[str] = Field(None, max_length=1000)
    n8n_execution_id: Optional[str] = None


@router.post("/events/analyze", status_code=202)
def analyze_event(body: EventAnalysisRequest, db: DB):
    agent = db.scalar(select(Agent).where(Agent.slug == "operations-agent"))
    if not agent or not agent.enabled:
        raise HTTPException(409, "The Operations Agent is disabled")
    task = (
        "An important event was detected by the platform. Assess its severity and business impact. Use metrics to check whether it is "
        "part of a trend. Do not take actions; only assess. Clearly mark causes as hypotheses."
    )
    run = runtime.start_run(db, agent, {"task": task, "context": {"event": body.event}, "output_schema": "event_assessment"}, trigger="n8n", callback_url=body.resume_url)
    db.commit()
    return {"run_id": str(run.id)}


class ApprovalRequest(BaseModel):
    document_id: Optional[uuid.UUID] = None
    action_type: Optional[str] = Field(None, max_length=60)
    title: Optional[str] = Field(None, max_length=300)
    summary: Optional[str] = Field(None, max_length=10000)
    reason: str = Field("", max_length=2000)
    payload: dict = Field(default_factory=dict)


@router.post("/approvals", status_code=201)
def request_approval(body: ApprovalRequest, db: DB):
    """Approval requests created by n8n routing workflows (e.g. financial documents)."""
    if body.document_id:
        doc = db.get(Document, body.document_id)
        if not doc:
            raise HTTPException(404, "Document not found")
        from app.services.documents import request_document_approval

        approval = request_document_approval(db, doc, requested_by="n8n", reason=body.reason)
    else:
        if not body.action_type or not body.title:
            raise HTTPException(422, "action_type and title are required when no document_id is given")
        if body.action_type not in approval_svc.ACTION_TYPES:
            raise HTTPException(422, "Unknown action type")
        rule = approval_svc.evaluate(db, body.action_type, body.payload)
        approval = approval_svc.create_approval(db, action_type=body.action_type, title=body.title, summary=body.summary or "", reasoning=body.reason, payload=body.payload, rule=rule, requested_by="n8n")
    db.commit()
    return {"approval_id": str(approval.id), "status": approval.status}


class NotificationIn(BaseModel):
    title: str = Field(..., min_length=1, max_length=300)
    message: str = Field("", max_length=5000)
    severity: str = Field("info", pattern="^(info|success|warning|critical)$")
    link: Optional[str] = Field(None, max_length=500, pattern=r"^/")


@router.post("/notifications", status_code=201)
def post_notification(body: NotificationIn, db: DB):
    n = notify(db, body.title, body.message, severity=body.severity, link=body.link, source="n8n")
    db.commit()
    return {"notification_id": str(n.id)}


@router.get("/documents/{document_id}")
def get_document(document_id: uuid.UUID, db: DB):
    d = db.get(Document, document_id)
    if not d:
        raise HTTPException(404, "Document not found")
    return {"id": str(d.id), "filename": d.filename, "status": d.status, "doc_type": d.doc_type, "extracted_data": d.extracted_data, "validation_issues": d.validation_issues}
