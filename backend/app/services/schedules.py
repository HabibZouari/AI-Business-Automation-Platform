"""Nexus-side scheduled automation (cron), evaluated by Celery beat every 30 seconds.

n8n workflows can also have their own Schedule Triggers; Nexus schedules exist so users can
schedule workflows, agent runs and reports centrally without editing workflows.
"""
import logging
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from croniter import croniter
from sqlalchemy import select

from app.agents import runtime
from app.db.base import utcnow
from app.db.session import session_scope
from app.models import Agent, Schedule, Workflow
from app.services import reports
from app.services.notifications import notify
from app.services.workflows import WorkflowError, trigger_workflow

log = logging.getLogger(__name__)


def next_run(cron: str, tz: str, after: datetime | None = None) -> datetime:
    zone = ZoneInfo(tz)
    base = (after or utcnow()).astimezone(zone)
    return croniter(cron, base).get_next(datetime).astimezone(timezone.utc)


def validate_cron(cron: str, tz: str) -> None:
    if not croniter.is_valid(cron):
        raise ValueError("Invalid cron expression")
    ZoneInfo(tz)  # raises if unknown


def run_schedule(db, schedule: Schedule) -> str:
    if schedule.target_type == "workflow":
        wf = db.get(Workflow, schedule.target_id)
        if wf is None:
            raise WorkflowError("Target workflow no longer exists")
        execution = trigger_workflow(db, wf, {**(schedule.payload or {}), "schedule": schedule.name}, source="schedule")
        return f"workflow execution {execution.id}"
    if schedule.target_type == "agent":
        agent = db.get(Agent, schedule.target_id)
        if agent is None:
            raise ValueError("Target agent no longer exists")
        task = (schedule.payload or {}).get("task") or f"Scheduled run: {schedule.name}"
        run = runtime.start_run(db, agent, {"task": task, "context": (schedule.payload or {}).get("context")}, trigger="schedule")
        return f"agent run {run.id}"
    if schedule.target_type == "report":
        days = int((schedule.payload or {}).get("period_days", 7))
        end = utcnow()
        report = reports.create_report(db, end - timedelta(days=days), end, source="schedule")
        return f"report {report.id}"
    raise ValueError(f"Unknown target type {schedule.target_type}")


def tick() -> int:
    fired = 0
    with session_scope() as db:
        due = db.scalars(
            select(Schedule).where(Schedule.enabled.is_(True), Schedule.next_run_at.is_not(None), Schedule.next_run_at <= utcnow()).with_for_update(skip_locked=True)
        ).all()
        for schedule in due:
            try:
                with db.begin_nested():
                    detail = run_schedule(db, schedule)
                schedule.last_status = "success"
                schedule.last_error = None
                log.info("schedule %s fired: %s", schedule.name, detail)
            except Exception as exc:
                schedule.last_status = "error"
                schedule.last_error = str(exc)[:2000]
                notify(db, f"Schedule failed: {schedule.name}", str(exc), severity="critical", link="/workflows?tab=schedules", source="scheduler")
            schedule.last_run_at = utcnow()
            schedule.next_run_at = next_run(schedule.cron, schedule.timezone)
            fired += 1
    return fired
