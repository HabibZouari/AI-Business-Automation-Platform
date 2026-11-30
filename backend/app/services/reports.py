"""Business reports: deterministic metric snapshot + Reporting Agent narrative.

Numbers in a report always come from the metric catalog; the agent only writes the
narrative (summary, highlights, recommendations) and is instructed to use those numbers.
"""
import csv
import html
import io
import json
import uuid
from datetime import datetime, timedelta
from typing import Optional

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.agents import runtime
from app.db.session import session_scope
from app.models import Agent, Report
from app.services import metrics
from app.services.anomalies import detect
from app.services.events import emit_event
from app.services.notifications import notify

REPORT_METRICS = [
    "emails_received", "emails_urgent", "emails_by_category", "documents_processed", "documents_with_issues", "documents_by_type",
    "invoice_value_processed", "workflow_executions", "workflow_executions_success", "workflow_executions_failed", "workflow_success_rate",
    "avg_workflow_duration_seconds", "agent_runs", "agent_success_rate", "avg_agent_run_seconds", "tokens_used", "approvals_requested",
    "approvals_approved", "approvals_rejected", "avg_approval_hours", "tasks_created", "tasks_completed", "time_saved_minutes",
]


def snapshot(db: Session, start: datetime, end: datetime) -> dict:
    span = end - start
    prev_start, prev_end = start - span, start
    current = {k: metrics.compute(db, k, start, end) for k in REPORT_METRICS}
    previous = {k: metrics.compute(db, k, prev_start, prev_end).get("value") for k in REPORT_METRICS}
    changes = {}
    for k, cur in current.items():
        a, b = cur.get("value"), previous.get(k)
        if isinstance(a, (int, float)) and isinstance(b, (int, float)) and b:
            changes[k] = round(100.0 * (a - b) / b, 1)
    data = {
        "period": {"start": start.isoformat(), "end": end.isoformat()},
        "previous_period": {"start": prev_start.isoformat(), "end": prev_end.isoformat()},
        "current": current,
        "previous": previous,
        "change_pct": changes,
        "per_workflow": metrics.per_workflow_stats(db, start, end),
        "per_agent": metrics.per_agent_stats(db, start, end),
    }
    return json.loads(json.dumps(data, default=str))  # JSONB-safe (datetimes -> ISO strings)


def create_report(db: Session, start: datetime, end: datetime, *, source: str = "manual", user_id: Optional[uuid.UUID] = None, callback_url: Optional[str] = None, title: Optional[str] = None) -> Report:
    data = snapshot(db, start, end)
    anomalies = detect(db, end_date=end)
    report = Report(
        title=title or f"Business report {start.date().isoformat()} – {end.date().isoformat()}",
        period_start=start,
        period_end=end,
        status="pending",
        metrics=data,
        anomalies=anomalies,
        source=source,
        created_by=user_id,
    )
    db.add(report)
    db.flush()
    agent = db.scalar(select(Agent).where(Agent.slug == "reporting-agent"))
    if agent is None or not agent.enabled:
        report.status = "completed"
        report.narrative = "The Reporting Agent is disabled; this report contains metrics only."
        emit_event(db, "report.generated", {"report_id": str(report.id), "title": report.title})
        return report
    compact = {k: {"value": v.get("value"), "unit": v.get("unit"), **({"breakdown": v["breakdown"]} if "breakdown" in v else {})} for k, v in data["current"].items()}
    run = runtime.start_run(
        db,
        agent,
        {
            "report_id": str(report.id),
            "period": {"start": start.date().isoformat(), "end": end.date().isoformat()},
            "metrics": {"current": compact, "previous": data["previous"], "change_pct": data["change_pct"], "anomalies": anomalies},
            "task": f"Write the business report for {start.date().isoformat()} to {end.date().isoformat()}.",
        },
        trigger=source if source in ("n8n", "schedule") else "manual",
        user_id=user_id,
        callback_url=callback_url,
    )
    report.agent_run_id = run.id
    return report


def apply_report_result(report_id: uuid.UUID, run_id: uuid.UUID, output: dict) -> None:
    narrative = output.get("narrative") or {}
    with session_scope() as db:
        report = db.get(Report, report_id)
        if report is None:
            return
        report.narrative = narrative.get("executive_summary")
        report.highlights = narrative.get("highlights", []) + [f"Concern: {c}" for c in narrative.get("concerns", [])]
        report.recommendations = narrative.get("recommendations", [])
        report.metrics = {**report.metrics, "data_limitations": narrative.get("data_limitations", [])}
        report.status = "completed"
        emit_event(db, "report.generated", {"report_id": str(report.id), "title": report.title})
        notify(db, f"Report ready: {report.title}", (report.narrative or "")[:300], severity="success", link=f"/analytics/reports/{report.id}", source="reporting-agent")


def mark_report_failed(report_id: uuid.UUID, error: str) -> None:
    with session_scope() as db:
        report = db.get(Report, report_id)
        if report and report.status == "pending":
            report.status = "failed"
            report.narrative = f"Report generation failed: {error}"


# --- rendering ------------------------------------------------------------------------------


def _fmt(v) -> str:
    if v is None:
        return "n/a"
    if isinstance(v, float):
        return f"{v:,.2f}".rstrip("0").rstrip(".")
    if isinstance(v, int):
        return f"{v:,}"
    return str(v)


def metric_rows(report: Report) -> list[dict]:
    cur = (report.metrics or {}).get("current", {})
    prev = (report.metrics or {}).get("previous", {})
    change = (report.metrics or {}).get("change_pct", {})
    rows = []
    for k, m in cur.items():
        if m.get("kind") == "breakdown":
            continue
        rows.append({"metric": m.get("label", k), "key": k, "value": m.get("value"), "unit": m.get("unit"), "previous": prev.get(k), "change_pct": change.get(k), "note": m.get("note") or ("estimate" if m.get("estimate") else "")})
    return rows


def to_markdown(report: Report) -> str:
    lines = [f"# {report.title}", "", f"Period: {report.period_start.date()} – {report.period_end.date()}", ""]
    if report.narrative:
        lines += ["## Executive summary", "", report.narrative, ""]
    if report.highlights:
        lines += ["## Highlights", ""] + [f"- {h}" for h in report.highlights] + [""]
    if report.recommendations:
        lines += ["## Recommendations", ""] + [f"- {r}" for r in report.recommendations] + [""]
    lines += ["## Metrics", "", "| Metric | Value | Previous | Change |", "|---|---:|---:|---:|"]
    for r in metric_rows(report):
        change = f"{r['change_pct']:+.1f}%" if isinstance(r["change_pct"], (int, float)) else "–"
        lines.append(f"| {r['metric']} | {_fmt(r['value'])} {r['unit'] if r['unit'] not in ('%',) else '%'} | {_fmt(r['previous'])} | {change} |")
    if report.anomalies:
        lines += ["", "## Anomalies", ""] + [f"- {a['label']} on {a['date']}: {a['value']} (expected â‰ˆ {a['expected']}, z = {a['z_score']})" for a in report.anomalies]
    limitations = (report.metrics or {}).get("data_limitations") or []
    if limitations:
        lines += ["", "## Data limitations", ""] + [f"- {x}" for x in limitations]
    lines += ["", "_Time saved is an estimate based on configured baselines. All other figures are computed from Nexus operational data._"]
    return "\n".join(lines)


def to_html(report: Report) -> str:
    e = html.escape
    rows = "".join(
        f"<tr><td>{e(r['metric'])}</td><td style='text-align:right'>{e(_fmt(r['value']))} {e(str(r['unit'] or ''))}</td>"
        f"<td style='text-align:right'>{e(_fmt(r['previous']))}</td><td style='text-align:right'>{e(f'{r['change_pct']:+.1f}%') if isinstance(r['change_pct'], (int, float)) else '–'}</td></tr>"
        for r in metric_rows(report)
    )
    hl = "".join(f"<li>{e(h)}</li>" for h in report.highlights or [])
    rec = "".join(f"<li>{e(r)}</li>" for r in report.recommendations or [])
    return (
        f"<div style='font-family:Segoe UI,Arial,sans-serif;max-width:720px'>"
        f"<h2>{e(report.title)}</h2><p style='color:#555'>Period: {report.period_start.date()} – {report.period_end.date()}</p>"
        f"<h3>Executive summary</h3><p>{e(report.narrative or '')}</p>"
        + (f"<h3>Highlights</h3><ul>{hl}</ul>" if hl else "")
        + (f"<h3>Recommendations</h3><ul>{rec}</ul>" if rec else "")
        + f"<h3>Metrics</h3><table cellpadding='6' style='border-collapse:collapse;width:100%'><tr style='background:#f3f4f6'><th align='left'>Metric</th><th>Value</th><th>Previous</th><th>Change</th></tr>{rows}</table>"
        "<p style='color:#777;font-size:12px'>Time saved is an estimate based on configured baselines.</p></div>"
    )


def to_csv(report: Report) -> str:
    buf = io.StringIO()
    writer = csv.DictWriter(buf, fieldnames=["metric", "key", "value", "unit", "previous", "change_pct", "note"])
    writer.writeheader()
    for r in metric_rows(report):
        writer.writerow(r)
    return buf.getvalue()


def callback_payload(report_id: uuid.UUID) -> dict:
    with session_scope() as db:
        report = db.get(Report, report_id)
        if report is None:
            return {}
        return {"report_id": str(report.id), "title": report.title, "html": to_html(report), "markdown": to_markdown(report), "status": report.status}
