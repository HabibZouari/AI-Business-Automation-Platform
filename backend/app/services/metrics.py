"""Metric catalog: the single, whitelisted source of business numbers.

Dashboards, KPIs, reports and the reporting agent all read metrics through this module, so
every number shown or narrated is computed from real application data with a documented
definition. Agents cannot run arbitrary SQL — they can only request catalog metrics.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta, timezone
from typing import Any, Callable, Optional

from sqlalchemy import Numeric, and_, case, cast, func, select
from sqlalchemy.orm import Session

from app.models import AgentRun, Approval, Document, EmailMessage, Report, Task, WorkflowExecution, Agent, Workflow
from app.services.app_settings import get_setting


@dataclass
class MetricDef:
    key: str
    label: str
    description: str
    unit: str
    kind: str  # count | avg | ratio | sum | breakdown | derived
    model: Any = None
    date_col: Any = None
    filters: Callable[[], list] = field(default=lambda: [])
    value_expr: Optional[Callable[[], Any]] = None
    group_expr: Optional[Callable[[], Any]] = None
    numerator: Optional[str] = None
    denominator: Optional[list[str]] = None
    higher_is_better: bool = True


def _secs(a, b):
    return func.extract("epoch", a - b)


CATALOG: dict[str, MetricDef] = {}


def _add(m: MetricDef) -> None:
    CATALOG[m.key] = m


# --- counts ---------------------------------------------------------------------------
_add(MetricDef("emails_received", "Emails received", "Emails received through n8n intake", "emails", "count", EmailMessage, EmailMessage.received_at))
_add(MetricDef("emails_urgent", "High/urgent emails", "Emails the agent classified as high or urgent priority", "emails", "count", EmailMessage, EmailMessage.received_at, lambda: [EmailMessage.priority.in_(["high", "urgent"])], higher_is_better=False))
_add(MetricDef("emails_analyzed", "Emails analysed", "Emails analysed by the email agent", "emails", "count", EmailMessage, EmailMessage.analyzed_at))
_add(MetricDef("documents_uploaded", "Documents uploaded", "Documents uploaded for processing", "documents", "count", Document, Document.created_at))
_add(MetricDef("documents_processed", "Documents processed", "Documents fully extracted and validated", "documents", "count", Document, Document.processed_at))
_add(MetricDef("documents_with_issues", "Documents with validation issues", "Processed documents that have at least one validation issue", "documents", "count", Document, Document.processed_at, lambda: [func.jsonb_array_length(Document.validation_issues) > 0], higher_is_better=False))
_add(MetricDef("workflow_executions", "Workflow executions", "n8n workflow executions", "executions", "count", WorkflowExecution, WorkflowExecution.started_at))
_add(MetricDef("workflow_executions_success", "Successful executions", "n8n executions that finished successfully", "executions", "count", WorkflowExecution, WorkflowExecution.started_at, lambda: [WorkflowExecution.status == "success"]))
_add(MetricDef("workflow_executions_failed", "Failed executions", "n8n executions that failed or crashed", "executions", "count", WorkflowExecution, WorkflowExecution.started_at, lambda: [WorkflowExecution.status.in_(["error", "crashed"])], higher_is_better=False))
_add(MetricDef("agent_runs", "Agent runs", "AI agent runs started", "runs", "count", AgentRun, AgentRun.created_at))
_add(MetricDef("agent_runs_completed", "Agent runs completed", "AI agent runs that completed", "runs", "count", AgentRun, AgentRun.created_at, lambda: [AgentRun.status == "completed"]))
_add(MetricDef("agent_runs_failed", "Agent runs failed", "AI agent runs that failed", "runs", "count", AgentRun, AgentRun.created_at, lambda: [AgentRun.status == "failed"], higher_is_better=False))
_add(MetricDef("approvals_requested", "Approvals requested", "Human approval requests created", "approvals", "count", Approval, Approval.created_at))
_add(MetricDef("approvals_approved", "Approvals approved", "Approval requests approved", "approvals", "count", Approval, Approval.decided_at, lambda: [Approval.status == "approved"]))
_add(MetricDef("approvals_rejected", "Approvals rejected", "Approval requests rejected", "approvals", "count", Approval, Approval.decided_at, lambda: [Approval.status == "rejected"]))
_add(MetricDef("tasks_created", "Tasks created", "Tasks created manually or by agents", "tasks", "count", Task, Task.created_at))
_add(MetricDef("tasks_completed", "Tasks completed", "Tasks marked done", "tasks", "count", Task, Task.completed_at))
_add(MetricDef("reports_generated", "Reports generated", "Business reports generated", "reports", "count", Report, Report.created_at, lambda: [Report.status == "completed"]))

# --- averages -------------------------------------------------------------------------
_add(MetricDef("avg_workflow_duration_seconds", "Avg workflow duration", "Mean duration of finished n8n executions", "seconds", "avg", WorkflowExecution, WorkflowExecution.started_at, lambda: [WorkflowExecution.finished_at.is_not(None)], lambda: _secs(WorkflowExecution.finished_at, WorkflowExecution.started_at), higher_is_better=False))
_add(MetricDef("avg_agent_run_seconds", "Avg agent run duration", "Mean duration of finished agent runs", "seconds", "avg", AgentRun, AgentRun.created_at, lambda: [AgentRun.finished_at.is_not(None), AgentRun.started_at.is_not(None)], lambda: _secs(AgentRun.finished_at, AgentRun.started_at), higher_is_better=False))
_add(MetricDef("avg_approval_hours", "Avg approval turnaround", "Mean time from approval request to decision", "hours", "avg", Approval, Approval.decided_at, lambda: [Approval.status.in_(["approved", "rejected"])], lambda: _secs(Approval.decided_at, Approval.created_at) / 3600.0, higher_is_better=False))
_add(MetricDef("avg_document_processing_seconds", "Avg document processing time", "Mean processing time of documents", "seconds", "avg", Document, Document.processed_at, lambda: [Document.processing_ms.is_not(None)], lambda: Document.processing_ms / 1000.0, higher_is_better=False))

# --- sums -----------------------------------------------------------------------------
_add(MetricDef("tokens_used", "LLM tokens used", "Input + output tokens consumed by agent runs", "tokens", "sum", AgentRun, AgentRun.created_at, value_expr=lambda: AgentRun.input_tokens + AgentRun.output_tokens, higher_is_better=False))
_add(MetricDef(
    "invoice_value_processed",
    "Invoice value processed",
    "Sum of extracted invoice totals for processed invoices, broken down by currency",
    "currency",
    "sum",
    Document,
    Document.processed_at,
    lambda: [Document.doc_type == "invoice", Document.status.in_(["validated", "needs_review", "approved"]), Document.extracted_data["total"].astext.op("~")(r"^-?[0-9]+(\.[0-9]+)?$")],
    lambda: cast(Document.extracted_data["total"].astext, Numeric),
    group_expr=lambda: func.coalesce(Document.extracted_data["currency"].astext, "UNKNOWN"),
))

# --- ratios ---------------------------------------------------------------------------
_add(MetricDef("workflow_success_rate", "Workflow success rate", "Successful / (successful + failed) executions", "%", "ratio", numerator="workflow_executions_success", denominator=["workflow_executions_success", "workflow_executions_failed"]))
_add(MetricDef("agent_success_rate", "Agent success rate", "Completed / (completed + failed) agent runs", "%", "ratio", numerator="agent_runs_completed", denominator=["agent_runs_completed", "agent_runs_failed"]))
_add(MetricDef("approval_rate", "Approval rate", "Approved / decided approval requests", "%", "ratio", numerator="approvals_approved", denominator=["approvals_approved", "approvals_rejected"]))

# --- breakdowns -----------------------------------------------------------------------
_add(MetricDef("emails_by_category", "Emails by category", "Email count per AI-assigned category", "emails", "breakdown", EmailMessage, EmailMessage.received_at, lambda: [EmailMessage.category.is_not(None)], group_expr=lambda: EmailMessage.category))
_add(MetricDef("emails_by_priority", "Emails by priority", "Email count per AI-assigned priority", "emails", "breakdown", EmailMessage, EmailMessage.received_at, lambda: [EmailMessage.priority.is_not(None)], group_expr=lambda: EmailMessage.priority))
_add(MetricDef("documents_by_type", "Documents by type", "Document count per classified type", "documents", "breakdown", Document, Document.created_at, lambda: [Document.doc_type.is_not(None)], group_expr=lambda: Document.doc_type))
_add(MetricDef("documents_by_status", "Documents by status", "Document count per status", "documents", "breakdown", Document, Document.created_at, group_expr=lambda: Document.status))
_add(MetricDef("executions_by_status", "Executions by status", "n8n execution count per status", "executions", "breakdown", WorkflowExecution, WorkflowExecution.started_at, group_expr=lambda: WorkflowExecution.status))
_add(MetricDef("runs_by_status", "Agent runs by status", "Agent run count per status", "runs", "breakdown", AgentRun, AgentRun.created_at, group_expr=lambda: AgentRun.status))

# --- derived --------------------------------------------------------------------------
_add(MetricDef("time_saved_minutes", "Estimated time saved", "Automated units × configured minutes-per-unit baselines (Settings). An estimate, not a measurement.", "minutes", "derived"))

TIME_SAVED_SOURCES = {
    "email_processed": "emails_analyzed",
    "document_processed": "documents_processed",
    "report_generated": "reports_generated",
    "workflow_execution": "workflow_executions_success",
    "task_created": "tasks_created",
}


def to_range(start: Optional[date | datetime], end: Optional[date | datetime], default_days: int = 30) -> tuple[datetime, datetime]:
    now = datetime.now(timezone.utc)

    def _dt(v, end_of_day=False):
        if v is None:
            return None
        if isinstance(v, datetime):
            return v if v.tzinfo else v.replace(tzinfo=timezone.utc)
        return datetime.combine(v, time.max if end_of_day else time.min, tzinfo=timezone.utc)

    end_dt = _dt(end, True) or now
    start_dt = _dt(start) or (end_dt - timedelta(days=default_days))
    if start_dt > end_dt:
        start_dt, end_dt = end_dt, start_dt
    return start_dt, end_dt


def _where(m: MetricDef, start: datetime, end: datetime) -> list:
    return [m.date_col.is_not(None), m.date_col >= start, m.date_col <= end, *m.filters()]


def compute(db: Session, key: str, start: datetime, end: datetime) -> dict[str, Any]:
    m = CATALOG.get(key)
    if m is None:
        raise KeyError(f"Unknown metric '{key}'")
    result: dict[str, Any] = {"metric": key, "label": m.label, "unit": m.unit, "kind": m.kind, "description": m.description}
    if m.kind == "count":
        result["value"] = db.scalar(select(func.count()).select_from(m.model).where(*_where(m, start, end))) or 0
    elif m.kind == "avg":
        v = db.scalar(select(func.avg(m.value_expr())).where(*_where(m, start, end)))
        result["value"] = round(float(v), 2) if v is not None else None
    elif m.kind == "sum" and m.group_expr is None:
        v = db.scalar(select(func.coalesce(func.sum(m.value_expr()), 0)).where(*_where(m, start, end)))
        result["value"] = float(v or 0)
    elif m.kind == "sum":
        rows = db.execute(select(m.group_expr().label("g"), func.sum(m.value_expr())).where(*_where(m, start, end)).group_by("g")).all()
        breakdown = {r[0]: round(float(r[1]), 2) for r in rows}
        result["breakdown"] = breakdown
        result["value"] = next(iter(breakdown.values())) if len(breakdown) == 1 else None
        if len(breakdown) == 1:
            result["unit"] = next(iter(breakdown))
        elif len(breakdown) > 1:
            result["note"] = "Multiple currencies; see breakdown (values are not summed across currencies)."
        else:
            result["value"] = 0
    elif m.kind == "breakdown":
        rows = db.execute(select(m.group_expr().label("g"), func.count()).select_from(m.model).where(*_where(m, start, end)).group_by("g")).all()
        result["breakdown"] = {str(r[0]): r[1] for r in rows}
        result["value"] = sum(result["breakdown"].values())
    elif m.kind == "ratio":
        num = compute(db, m.numerator, start, end)["value"]
        den = sum(compute(db, k, start, end)["value"] for k in m.denominator)
        result["value"] = round(100.0 * num / den, 1) if den else None
        result["sample_size"] = den
    elif m.kind == "derived":
        baselines = get_setting(db, "time_saved_baselines") or {}
        total = 0.0
        parts = {}
        for unit_key, metric_key in TIME_SAVED_SOURCES.items():
            count = compute(db, metric_key, start, end)["value"]
            minutes = float(baselines.get(unit_key, 0)) * count
            parts[unit_key] = {"count": count, "minutes_each": baselines.get(unit_key, 0), "minutes": minutes}
            total += minutes
        result["value"] = round(total, 1)
        result["breakdown"] = parts
        result["estimate"] = True
    return result


def timeseries(db: Session, key: str, start: datetime, end: datetime, granularity: str = "day") -> list[dict]:
    """Bucketed values for count/sum/avg metrics (zero-filled for count/sum)."""
    m = CATALOG.get(key)
    if m is None:
        raise KeyError(f"Unknown metric '{key}'")
    if m.kind not in ("count", "avg", "sum") or (m.kind == "sum" and m.group_expr is not None):
        raise ValueError(f"Metric '{key}' does not support time series")
    if granularity not in ("day", "week", "month"):
        raise ValueError("granularity must be day, week or month")
    bucket = func.date_trunc(granularity, m.date_col).label("bucket")
    if m.kind == "count":
        agg = func.count()
    elif m.kind == "sum":
        agg = func.sum(m.value_expr())
    else:
        agg = func.avg(m.value_expr())
    stmt = select(bucket, agg).where(*_where(m, start, end)).group_by(bucket).order_by(bucket)
    if m.kind == "count":
        stmt = stmt.select_from(m.model)
    rows = {r[0].date(): (float(r[1]) if r[1] is not None else None) for r in db.execute(stmt).all()}
    out = []
    cursor = start.date()
    if granularity == "week":
        cursor = cursor - timedelta(days=cursor.weekday())
    elif granularity == "month":
        cursor = cursor.replace(day=1)
    while cursor <= end.date():
        value = rows.get(cursor)
        if value is None and m.kind in ("count", "sum"):
            value = 0
        out.append({"date": cursor.isoformat(), "value": round(value, 2) if isinstance(value, float) else value})
        if granularity == "day":
            cursor += timedelta(days=1)
        elif granularity == "week":
            cursor += timedelta(days=7)
        else:
            cursor = (cursor.replace(day=28) + timedelta(days=4)).replace(day=1)
    return out


def catalog_list() -> list[dict]:
    return [
        {
            "key": m.key,
            "label": m.label,
            "description": m.description,
            "unit": m.unit,
            "kind": m.kind,
            "timeseries": m.kind in ("count", "avg") or (m.kind == "sum" and m.group_expr is None),
            "higher_is_better": m.higher_is_better,
        }
        for m in CATALOG.values()
    ]


def per_workflow_stats(db: Session, start: datetime, end: datetime) -> list[dict]:
    dur = _secs(WorkflowExecution.finished_at, WorkflowExecution.started_at)
    rows = db.execute(
        select(
            Workflow.id,
            Workflow.name,
            func.count(WorkflowExecution.id),
            func.count(case((WorkflowExecution.status == "success", 1))),
            func.count(case((WorkflowExecution.status.in_(["error", "crashed"]), 1))),
            func.avg(case((WorkflowExecution.finished_at.is_not(None), dur))),
            func.max(WorkflowExecution.started_at),
        )
        .join(WorkflowExecution, WorkflowExecution.workflow_id == Workflow.id)
        .where(WorkflowExecution.started_at >= start, WorkflowExecution.started_at <= end)
        .group_by(Workflow.id, Workflow.name)
        .order_by(func.count(WorkflowExecution.id).desc())
    ).all()
    return [
        {
            "workflow_id": str(r[0]),
            "name": r[1],
            "executions": r[2],
            "success": r[3],
            "failed": r[4],
            "success_rate": round(100.0 * r[3] / (r[3] + r[4]), 1) if (r[3] + r[4]) else None,
            "avg_duration_seconds": round(float(r[5]), 2) if r[5] is not None else None,
            "last_execution_at": r[6],
        }
        for r in rows
    ]


def per_agent_stats(db: Session, start: datetime, end: datetime) -> list[dict]:
    dur = _secs(AgentRun.finished_at, AgentRun.started_at)
    rows = db.execute(
        select(
            Agent.id,
            Agent.name,
            Agent.template,
            func.count(AgentRun.id),
            func.count(case((AgentRun.status == "completed", 1))),
            func.count(case((AgentRun.status == "failed", 1))),
            func.count(case((AgentRun.status == "awaiting_approval", 1))),
            func.avg(case((and_(AgentRun.finished_at.is_not(None), AgentRun.started_at.is_not(None)), dur))),
            func.coalesce(func.sum(AgentRun.input_tokens + AgentRun.output_tokens), 0),
            func.coalesce(func.avg(AgentRun.steps_count), 0),
        )
        .join(AgentRun, AgentRun.agent_id == Agent.id)
        .where(AgentRun.created_at >= start, AgentRun.created_at <= end)
        .group_by(Agent.id, Agent.name, Agent.template)
        .order_by(func.count(AgentRun.id).desc())
    ).all()
    return [
        {
            "agent_id": str(r[0]),
            "name": r[1],
            "template": r[2],
            "runs": r[3],
            "completed": r[4],
            "failed": r[5],
            "awaiting_approval": r[6],
            "success_rate": round(100.0 * r[4] / (r[4] + r[5]), 1) if (r[4] + r[5]) else None,
            "avg_duration_seconds": round(float(r[7]), 2) if r[7] is not None else None,
            "tokens": int(r[8]),
            "avg_steps": round(float(r[9]), 1),
        }
        for r in rows
    ]
