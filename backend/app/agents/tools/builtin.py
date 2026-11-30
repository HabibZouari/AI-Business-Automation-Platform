"""Built-in tools available to agents.

Every tool receives the run context and a DB session, works only on data the agent is
authorized for, and returns a JSON-serializable dict. Side-effecting tools declare an
`action_type` so approval rules apply to them.
"""
import uuid
from datetime import date, datetime, timedelta, timezone
from typing import Any, Literal, Optional

from typing import Annotated

from pydantic import BeforeValidator, Field, field_validator

from app.agents.lenient import LenientModel as BaseModel
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from app.agents.context import RunContext
from app.agents.tools.registry import ToolSpec, register
from app.db.base import utcnow
from app.models import Document, EmailMessage, Task, Workflow
from app.services import knowledge, metrics
from app.services.app_settings import internal_domains
from app.services.events import emit_event
from app.services.notifications import notify


def _optional_ref(value):
    """Optional reference ids: placeholders from the model (e.g. '[id]', '') become None."""
    if value in (None, ""):
        return None
    try:
        return uuid.UUID(str(value))
    except ValueError:
        return None


OptionalRef = Annotated[Optional[uuid.UUID], BeforeValidator(_optional_ref)]


class ToolError(Exception):
    """Expected tool failure; the message is returned to the model."""


# --- knowledge -----------------------------------------------------------------------------


class SearchKnowledgeArgs(BaseModel):
    query: str = Field(..., min_length=2, max_length=500, description="What to look up in the knowledge base")
    top_k: int = Field(5, ge=1, le=10)


def _search_knowledge(ctx: RunContext, db: Session, args: SearchKnowledgeArgs) -> dict:
    if not ctx.collection_ids:
        return {"results": [], "note": "This agent has no knowledge collections assigned."}
    hits = knowledge.search(db, args.query, ctx.collection_ids, args.top_k, ctx.llm_cfg)
    return {
        "results": [
            {"citation": h["citation"], "source": h["source_title"], "collection": h["collection"], "content": h["content"][:1500]}
            for h in hits
        ],
        "instruction": "Cite sources you rely on as [source: <citation>].",
    }


register(ToolSpec("search_knowledge_base", "Semantic + keyword search over the knowledge collections this agent is authorized to read. Returns passages with citations.", SearchKnowledgeArgs, _search_knowledge, category="knowledge", returns_untrusted=True))


# --- metrics ---------------------------------------------------------------------------------


class QueryMetricsArgs(BaseModel):
    metrics: list[str] = Field(..., min_length=1, max_length=30, description="Metric keys from list_metrics")
    start_date: Optional[date] = Field(None, description="Inclusive start date (YYYY-MM-DD); default 30 days ago")
    end_date: Optional[date] = Field(None, description="Inclusive end date (YYYY-MM-DD); default today")
    include_timeseries: bool = Field(False, description="Also return daily values (count/avg metrics only)")


def _query_metrics(ctx: RunContext, db: Session, args: QueryMetricsArgs) -> dict:
    start, end = metrics.to_range(args.start_date, args.end_date)
    out: dict[str, Any] = {"period": {"start": start.date().isoformat(), "end": end.date().isoformat()}, "metrics": {}}
    for key in args.metrics:
        try:
            value = metrics.compute(db, key, start, end)
            if args.include_timeseries:
                try:
                    value["timeseries"] = metrics.timeseries(db, key, start, end)
                except ValueError:
                    pass
            out["metrics"][key] = value
        except KeyError:
            out["metrics"][key] = {"error": "unknown metric - call list_metrics"}
    return out


class NoArgs(BaseModel):
    pass


class QueryDatasetArgs(BaseModel):
    dataset: str = Field(..., max_length=200, description="Dataset name from list_datasets")
    column: Optional[str] = Field(None, max_length=200, description="Numeric column (not needed for count)")
    aggregation: Literal["sum", "avg", "min", "max", "count"] = "sum"
    start_date: Optional[date] = None
    end_date: Optional[date] = None
    daily: bool = Field(False, description="Also return daily values")


def _query_dataset(ctx: RunContext, db: Session, args: QueryDatasetArgs) -> dict:
    from app.models import Dataset
    from app.services import datasets

    ds = db.scalar(select(Dataset).where(Dataset.name == args.dataset))
    if ds is None:
        raise ToolError("dataset not found - call list_datasets")
    start, end = metrics.to_range(args.start_date, args.end_date)
    try:
        value = datasets.aggregate(db, ds, args.column, args.aggregation, start, end)
    except (ValueError, KeyError) as exc:
        raise ToolError(str(exc))
    out = {"dataset": ds.name, "column": args.column, "aggregation": args.aggregation, "period": {"start": start.date().isoformat(), "end": end.date().isoformat()}, "value": value}
    if args.daily:
        out["daily"] = datasets.aggregate_series(db, ds, args.column, args.aggregation, start, end)
    return out


def _list_datasets(ctx: RunContext, db: Session, args: "NoArgs") -> dict:
    from app.models import Dataset

    return {"datasets": [{"name": d.name, "description": d.description, "columns": d.columns, "date_column": d.date_column, "rows": d.row_count} for d in db.scalars(select(Dataset))]}


register(ToolSpec("query_dataset", "Aggregate a numeric column of an uploaded business dataset (sum/avg/min/max/count) over a date range.", QueryDatasetArgs, _query_dataset, category="analytics"))
register(ToolSpec("list_datasets", "List uploaded business datasets and their columns.", NoArgs, _list_datasets, category="analytics"))
register(ToolSpec("query_business_metrics", "Compute business metrics from real operational data for a date range. Only catalog metrics are available.", QueryMetricsArgs, _query_metrics, category="analytics"))
register(ToolSpec("list_metrics", "List available business metrics with definitions.", NoArgs, lambda ctx, db, a: {"metrics": metrics.catalog_list()}, category="analytics"))


# --- emails ----------------------------------------------------------------------------------


class SearchEmailsArgs(BaseModel):
    query: Optional[str] = Field(None, max_length=200, description="Text to match in subject/sender/body")
    category: Optional[str] = None
    priority: Optional[Literal["low", "medium", "high", "urgent"]] = None
    days: int = Field(14, ge=1, le=365)
    limit: int = Field(10, ge=1, le=50)


def _search_emails(ctx: RunContext, db: Session, args: SearchEmailsArgs) -> dict:
    stmt = select(EmailMessage).where(EmailMessage.received_at >= utcnow() - timedelta(days=args.days))
    if args.query:
        like = f"%{args.query}%"
        stmt = stmt.where(or_(EmailMessage.subject.ilike(like), EmailMessage.from_address.ilike(like), EmailMessage.body.ilike(like)))
    if args.category:
        stmt = stmt.where(EmailMessage.category == args.category)
    if args.priority:
        stmt = stmt.where(EmailMessage.priority == args.priority)
    rows = db.scalars(stmt.order_by(EmailMessage.received_at.desc()).limit(args.limit)).all()
    return {
        "emails": [
            {
                "id": str(e.id),
                "from": e.from_address,
                "subject": e.subject,
                "received_at": e.received_at.isoformat(),
                "category": e.category,
                "priority": e.priority,
                "summary": e.summary,
                "status": e.status,
            }
            for e in rows
        ]
    }


register(ToolSpec("search_emails", "Search recently received emails and their AI analysis.", SearchEmailsArgs, _search_emails, category="email", returns_untrusted=True))


class SaveDraftArgs(BaseModel):
    email_id: uuid.UUID
    reply: str = Field(..., min_length=1, max_length=8000)


def _save_draft(ctx: RunContext, db: Session, args: SaveDraftArgs) -> dict:
    email = db.get(EmailMessage, args.email_id)
    if not email:
        raise ToolError("email not found")
    email.suggested_reply = args.reply
    return {"saved": True, "email_id": str(email.id)}


register(ToolSpec("save_email_draft", "Store a drafted reply on an email for humans to review (does not send anything).", SaveDraftArgs, _save_draft, risk="write", category="email"))


class SendEmailArgs(BaseModel):
    to: str = Field(..., max_length=320, description="Recipient email address")
    subject: str = Field(..., min_length=1, max_length=300)
    body: str = Field(..., min_length=1, max_length=20000)
    in_reply_to_email_id: OptionalRef = Field(None, description="Nexus id of the email being answered")

    @field_validator("to")
    @classmethod
    def _valid_address(cls, v: str) -> str:
        v = v.strip()
        if "@" not in v or " " in v or v.count("@") != 1:
            raise ValueError("invalid email address")
        return v


def _email_policy(ctx: RunContext, db: Session, args: SendEmailArgs) -> dict:
    domain = args.to.split("@", 1)[1].lower()
    return {"recipient": args.to, "recipient_domain": domain, "is_external": domain not in internal_domains(db)}


def _send_email(ctx: RunContext, db: Session, args: SendEmailArgs) -> dict:
    from app.services.workflows import WorkflowError, trigger_pack_workflow

    payload = {"to": args.to, "subject": args.subject, "body": args.body}
    if args.in_reply_to_email_id:
        email = db.get(EmailMessage, args.in_reply_to_email_id)
        if email:
            payload["in_reply_to"] = email.message_id
            email.status = "actioned"
    try:
        execution = trigger_pack_workflow(db, "send_email", payload, source="agent", agent_run_id=ctx.run_id)
    except WorkflowError as exc:
        raise ToolError(str(exc))
    return {"status": "sent_to_n8n", "workflow_execution_id": str(execution.id), "n8n_execution_id": execution.n8n_execution_id}


register(
    ToolSpec(
        "send_email",
        "Send an email through the n8n 'Send Email' workflow. Emails to external recipients require human approval.",
        SendEmailArgs,
        _send_email,
        risk="external",
        category="email",
        action_type="send_email",
        policy_params=_email_policy,
        describe=lambda ctx, db, a: (f"Send email to {a.to}: {a.subject}", f"To: {a.to}\nSubject: {a.subject}\n\n{a.body}"),
    )
)


# --- documents -------------------------------------------------------------------------------


class GetDocumentArgs(BaseModel):
    document_id: uuid.UUID


def _get_document(ctx: RunContext, db: Session, args: GetDocumentArgs) -> dict:
    d = db.get(Document, args.document_id)
    if not d:
        raise ToolError("document not found")
    return {
        "id": str(d.id),
        "filename": d.filename,
        "status": d.status,
        "doc_type": d.doc_type,
        "extracted_data": d.extracted_data,
        "validation_issues": d.validation_issues,
        "text_excerpt": (d.text or "")[:3000],
    }


class SearchDocumentsArgs(BaseModel):
    query: str = Field(..., min_length=2, max_length=200)
    doc_type: Optional[str] = None
    limit: int = Field(10, ge=1, le=25)


def _search_documents(ctx: RunContext, db: Session, args: SearchDocumentsArgs) -> dict:
    q = func.websearch_to_tsquery("english", args.query)
    stmt = select(Document, func.ts_rank_cd(Document.tsv, q).label("rank")).where(Document.tsv.op("@@")(q))
    if args.doc_type:
        stmt = stmt.where(Document.doc_type == args.doc_type)
    rows = db.execute(stmt.order_by(func.ts_rank_cd(Document.tsv, q).desc()).limit(args.limit)).all()
    return {
        "documents": [
            {"id": str(d.id), "filename": d.filename, "doc_type": d.doc_type, "status": d.status, "extracted_data": d.extracted_data}
            for d, _ in rows
        ]
    }


register(ToolSpec("get_document", "Read a processed document's extracted data and validation issues.", GetDocumentArgs, _get_document, category="documents", returns_untrusted=True))
register(ToolSpec("search_documents", "Full-text search over processed documents.", SearchDocumentsArgs, _search_documents, category="documents", returns_untrusted=True))


class UpdateDocumentStatusArgs(BaseModel):
    document_id: uuid.UUID
    status: Literal["approved", "rejected", "needs_review"]
    note: str = Field("", max_length=1000)


def _update_document_status(ctx: RunContext, db: Session, args: UpdateDocumentStatusArgs) -> dict:
    d = db.get(Document, args.document_id)
    if not d:
        raise ToolError("document not found")
    d.status = args.status
    d.review_note = args.note or d.review_note
    d.reviewed_at = utcnow()
    emit_event(db, "document.reviewed", {"document_id": str(d.id), "status": d.status, "by": f"agent:{ctx.agent_slug}"})
    return {"document_id": str(d.id), "status": d.status}


register(
    ToolSpec(
        "update_document_status",
        "Change a document's review status. This is a sensitive record update and normally requires approval.",
        UpdateDocumentStatusArgs,
        _update_document_status,
        risk="write",
        category="documents",
        action_type="update_record",
        policy_params=lambda ctx, db, a: {"record_type": "document", "new_status": a.status},
        describe=lambda ctx, db, a: (f"Set document status to {a.status}", f"Document {a.document_id} -> {a.status}. Note: {a.note}"),
    )
)


# --- tasks & notifications -------------------------------------------------------------------


class CreateTaskArgs(BaseModel):
    title: str = Field(..., min_length=3, max_length=300)
    description: str = Field("", max_length=4000)
    priority: Literal["low", "medium", "high", "urgent"] = "medium"
    due_in_days: Optional[int] = Field(None, ge=0, le=365)
    related_email_id: OptionalRef = Field(None, description="Nexus email id (UUID) taken from a tool result or the task. Omit if you do not have one.")


def _create_task(ctx: RunContext, db: Session, args: CreateTaskArgs) -> dict:
    task = Task(
        title=args.title,
        description=args.description,
        priority=args.priority,
        due_date=(datetime.now(timezone.utc) + timedelta(days=args.due_in_days)) if args.due_in_days is not None else None,
        source="agent",
        agent_run_id=ctx.run_id,
        email_id=args.related_email_id if args.related_email_id and db.get(EmailMessage, args.related_email_id) else None,
    )
    db.add(task)
    db.flush()
    emit_event(db, "task.created", {"task_id": str(task.id), "title": task.title, "priority": task.priority, "agent": ctx.agent_slug})
    return {"task_id": str(task.id), "title": task.title}


class UpdateTaskArgs(BaseModel):
    task_id: uuid.UUID
    status: Literal["open", "in_progress", "done", "cancelled"]


def _update_task(ctx: RunContext, db: Session, args: UpdateTaskArgs) -> dict:
    task = db.get(Task, args.task_id)
    if not task:
        raise ToolError("task not found")
    task.status = args.status
    task.completed_at = utcnow() if args.status == "done" else None
    return {"task_id": str(task.id), "status": task.status}


class ListTasksArgs(BaseModel):
    status: Optional[Literal["open", "in_progress", "done", "cancelled"]] = None
    limit: int = Field(20, ge=1, le=100)


def _list_tasks(ctx: RunContext, db: Session, args: ListTasksArgs) -> dict:
    stmt = select(Task).order_by(Task.created_at.desc()).limit(args.limit)
    if args.status:
        stmt = stmt.where(Task.status == args.status)
    return {"tasks": [{"id": str(t.id), "title": t.title, "status": t.status, "priority": t.priority, "due_date": t.due_date} for t in db.scalars(stmt)]}


class NotifyArgs(BaseModel):
    title: str = Field(..., min_length=3, max_length=200)
    message: str = Field("", max_length=2000)
    severity: Literal["info", "success", "warning", "critical"] = "info"


def _notify(ctx: RunContext, db: Session, args: NotifyArgs) -> dict:
    n = notify(db, args.title, args.message, severity=args.severity, source=f"agent:{ctx.agent_slug}", link=f"/runs/{ctx.run_id}")
    return {"notification_id": str(n.id)}


register(ToolSpec("create_task", "Create a follow-up task for the team.", CreateTaskArgs, _create_task, risk="write", category="operations"))
register(ToolSpec("update_task", "Change the status of a task.", UpdateTaskArgs, _update_task, risk="write", category="operations"))
register(ToolSpec("list_tasks", "List tasks, optionally filtered by status.", ListTasksArgs, _list_tasks, category="operations"))
register(ToolSpec("create_notification", "Post an in-app notification to the team.", NotifyArgs, _notify, risk="write", category="operations"))


# --- workflows -------------------------------------------------------------------------------


class ListWorkflowsArgs(BaseModel):
    pass


def _list_workflows(ctx: RunContext, db: Session, args: ListWorkflowsArgs) -> dict:
    rows = db.scalars(select(Workflow).where(Workflow.archived.is_(False))).all()
    allowed = [
        {"key": w.key or w.n8n_workflow_id, "name": w.name, "description": w.description, "active": w.active, "risk_level": w.risk_level}
        for w in rows
        if (w.key or w.n8n_workflow_id) in ctx.allowed_workflows
    ]
    return {"workflows": allowed, "note": "Only workflows this agent is permitted to trigger are listed."}


class TriggerWorkflowArgs(BaseModel):
    workflow_key: str = Field(..., max_length=80, description="Key of a permitted workflow (see list_workflows)")
    payload: dict[str, Any] = Field(default_factory=dict, description="JSON payload passed to the workflow")
    reason: str = Field(..., min_length=5, max_length=1000, description="Why this workflow should run")


def _wf_lookup(db: Session, key: str) -> Optional[Workflow]:
    return db.scalar(select(Workflow).where(or_(Workflow.key == key, Workflow.n8n_workflow_id == key)))


def _wf_policy(ctx: RunContext, db: Session, args: TriggerWorkflowArgs) -> dict:
    wf = _wf_lookup(db, args.workflow_key)
    return {"workflow_key": args.workflow_key, "workflow_risk": wf.risk_level if wf else "unknown"}


def _trigger_workflow(ctx: RunContext, db: Session, args: TriggerWorkflowArgs) -> dict:
    from app.services.workflows import WorkflowError, trigger_workflow

    if args.workflow_key not in ctx.allowed_workflows:
        raise ToolError(f"Workflow '{args.workflow_key}' is not permitted for this agent")
    wf = _wf_lookup(db, args.workflow_key)
    if not wf:
        raise ToolError("workflow not found - it may not be synced from n8n yet")
    try:
        execution = trigger_workflow(db, wf, {**args.payload, "reason": args.reason}, source="agent", agent_run_id=ctx.run_id)
    except WorkflowError as exc:
        raise ToolError(str(exc))
    return {"workflow": wf.name, "workflow_execution_id": str(execution.id), "n8n_execution_id": execution.n8n_execution_id, "status": execution.status}


register(ToolSpec("list_workflows", "List n8n workflows this agent may trigger.", ListWorkflowsArgs, _list_workflows, category="automation"))
register(
    ToolSpec(
        "trigger_workflow",
        "Trigger a permitted n8n workflow with a JSON payload. High-risk workflows require human approval.",
        TriggerWorkflowArgs,
        _trigger_workflow,
        risk="external",
        category="automation",
        action_type="trigger_workflow",
        policy_params=_wf_policy,
        describe=lambda ctx, db, a: (f"Trigger workflow '{a.workflow_key}'", f"Reason: {a.reason}\nPayload: {a.payload}"),
    )
)


# --- delegation (orchestration) ---------------------------------------------------------------


class DelegateArgs(BaseModel):
    agent_slug: str = Field(..., max_length=80)
    task: str = Field(..., min_length=5, max_length=4000)


def _delegate(ctx: RunContext, db: Session, args: DelegateArgs) -> dict:
    from app.agents.runtime import run_child_agent

    return run_child_agent(ctx, args.agent_slug, args.task)


register(
    ToolSpec(
        "delegate_to_agent",
        "Ask another enabled agent to perform a sub-task and return its result (max depth 2).",
        DelegateArgs,
        _delegate,
        risk="write",
        category="orchestration",
        templates=("operations", "orchestrator", "custom"),
    )
)
