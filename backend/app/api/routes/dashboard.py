"""Main dashboard: live operational summary computed from application data."""
from datetime import date, timedelta
from typing import Optional

from fastapi import APIRouter
from sqlalchemy import func, select

from app.api.deps import DB, CurrentUser
from app.db.base import utcnow
from app.models import KPI, Agent, AgentRun, Approval, AuditLog, Event, Task, Workflow, WorkflowExecution
from app.services import datasets as ds_svc
from app.services import metrics

router = APIRouter(prefix="/dashboard", tags=["dashboard"])

EVENT_LABELS = {
    "email.received": "Email received",
    "email.analyzed": "Email analysed",
    "document.uploaded": "Document uploaded",
    "document.processed": "Document processed",
    "document.reviewed": "Document reviewed",
    "approval.requested": "Approval requested",
    "approval.decided": "Approval decided",
    "agent_run.completed": "Agent run completed",
    "agent_run.failed": "Agent run failed",
    "workflow_execution.failed": "Workflow failed",
    "anomaly.detected": "Anomaly detected",
    "report.generated": "Report generated",
    "task.created": "Task created",
}


def _describe(ev: Event) -> str:
    p = ev.payload or {}
    t = ev.type
    if t.startswith("email."):
        return f"{p.get('subject') or ''}" + (f" — {p.get('category')} / {p.get('priority')}" if t == "email.analyzed" else f" from {p.get('from', '')}")
    if t.startswith("document."):
        return f"{p.get('filename') or p.get('document_id', '')}" + (f" ({p.get('doc_type')}, {p.get('issue_count', 0)} issues)" if t == "document.processed" else (f" → {p.get('status')}" if p.get("status") else ""))
    if t.startswith("approval."):
        return p.get("title") or f"{p.get('action_type', '')} → {p.get('status', '')}"
    if t.startswith("agent_run."):
        return f"{p.get('agent', '')}" + (f": {str(p.get('error'))[:120]}" if p.get("error") else f" ({p.get('trigger', '')})")
    if t == "workflow_execution.failed":
        return f"{p.get('workflow', '')}: {str(p.get('error') or '')[:120]}"
    if t == "anomaly.detected":
        return f"{p.get('label')}: {p.get('value')} vs ≈{p.get('expected')} expected"
    if t == "task.created":
        return f"{p.get('title', '')} ({p.get('priority', '')})"
    if t == "report.generated":
        return p.get("title", "")
    return ""


@router.get("/summary")
def summary(db: DB, _: CurrentUser, days: int = 30):
    days = max(1, min(days, 365))
    end = utcnow()
    start = end - timedelta(days=days)

    def m(key):
        return metrics.compute(db, key, start, end)

    agents_total = db.scalar(select(func.count()).select_from(Agent))
    agents_enabled = db.scalar(select(func.count()).select_from(Agent).where(Agent.enabled.is_(True)))
    workflows_active = db.scalar(select(func.count()).select_from(Workflow).where(Workflow.active.is_(True), Workflow.archived.is_(False)))
    workflows_total = db.scalar(select(func.count()).select_from(Workflow).where(Workflow.archived.is_(False)))
    running = db.scalar(select(func.count()).select_from(WorkflowExecution).where(WorkflowExecution.status.in_(["running", "waiting", "pending"])))
    runs_active = db.scalar(select(func.count()).select_from(AgentRun).where(AgentRun.status.in_(["queued", "running"])))
    pending_approvals = db.scalar(select(func.count()).select_from(Approval).where(Approval.status == "pending"))
    open_tasks = db.scalar(select(func.count()).select_from(Task).where(Task.status.in_(["open", "in_progress"])))
    exec_series_ok = metrics.timeseries(db, "workflow_executions_success", start, end)
    exec_series_failed = metrics.timeseries(db, "workflow_executions_failed", start, end)
    runs_series = metrics.timeseries(db, "agent_runs", start, end)
    emails_series = metrics.timeseries(db, "emails_received", start, end)
    docs_series = metrics.timeseries(db, "documents_processed", start, end)
    kpis = [ds_svc.kpi_value(db, k, start, end, with_series=True) for k in db.scalars(select(KPI).order_by(KPI.position, KPI.created_at).limit(6))]
    return {
        "period": {"days": days, "start": start, "end": end},
        "counters": {
            "agents_total": agents_total,
            "agents_enabled": agents_enabled,
            "workflows_active": workflows_active,
            "workflows_total": workflows_total,
            "executions_success": m("workflow_executions_success")["value"],
            "executions_failed": m("workflow_executions_failed")["value"],
            "executions_running": running,
            "workflow_success_rate": m("workflow_success_rate")["value"],
            "agent_runs": m("agent_runs")["value"],
            "agent_runs_active": runs_active,
            "agent_success_rate": m("agent_success_rate")["value"],
            "pending_approvals": pending_approvals,
            "tasks_completed": m("tasks_completed")["value"],
            "tasks_created": m("tasks_created")["value"],
            "open_tasks": open_tasks,
            "emails_received": m("emails_received")["value"],
            "documents_processed": m("documents_processed")["value"],
        },
        "time_saved": m("time_saved_minutes"),
        "invoice_value": m("invoice_value_processed"),
        "charts": {
            "executions": [{"date": a["date"], "success": a["value"], "failed": b["value"]} for a, b in zip(exec_series_ok, exec_series_failed)],
            "activity": [{"date": a["date"], "agent_runs": a["value"], "emails": b["value"], "documents": c["value"]} for a, b, c in zip(runs_series, emails_series, docs_series)],
            "emails_by_category": m("emails_by_category").get("breakdown", {}),
            "documents_by_type": m("documents_by_type").get("breakdown", {}),
        },
        "kpis": kpis,
        "agents": metrics.per_agent_stats(db, start, end),
    }


@router.get("/activity")
def activity(db: DB, _: CurrentUser, limit: int = 30, before: Optional[str] = None):
    limit = max(1, min(limit, 100))
    stmt = select(Event).order_by(Event.created_at.desc()).limit(limit)
    events = db.scalars(stmt).all()
    audit_rows = db.scalars(
        select(AuditLog).where(AuditLog.action.in_(["workflow.trigger", "agent.run", "integration.update", "workflow.install_pack", "document.correct"])).order_by(AuditLog.created_at.desc()).limit(10)
    ).all()
    items = [
        {"id": str(e.id), "kind": "event", "type": e.type, "label": EVENT_LABELS.get(e.type, e.type), "detail": _describe(e), "source": e.source, "payload": e.payload, "at": e.created_at}
        for e in events
    ] + [
        {"id": str(a.id), "kind": "audit", "type": a.action, "label": a.action.replace(".", " ").replace("_", " ").capitalize(), "detail": a.actor_label or "", "source": a.actor_type, "payload": a.details, "at": a.created_at}
        for a in audit_rows
    ]
    items.sort(key=lambda x: x["at"], reverse=True)
    return items[:limit]
