"""Idempotent start-up seeding: settings, approval rules, system agents, checkpointer tables."""
import logging

from sqlalchemy import select

from app.db.base import utcnow
from app.db.session import session_scope
from app.models import Agent, AppSetting

log = logging.getLogger("nexus.bootstrap")

DEFAULT_SETTINGS = {
    # Minutes of manual work each automated unit replaces. Used for the "estimated time
    # saved" metric; shown as an estimate and editable in Settings.
    "time_saved_baselines": {
        "email_processed": 4,
        "document_processed": 12,
        "report_generated": 45,
        "workflow_execution": 3,
        "task_created": 2,
    },
    # Recipients on these domains are internal (no approval needed to email them).
    "internal_email_domains": {"domains": ["example.com"]},
    # Mailbox that n8n notifies about urgent emails and alerts.
    "notification_recipients": {"emails": ["ops@example.com"]},
    "anomaly_detection": {"z_threshold": 2.5, "min_points": 7, "lookback_days": 30},
}


def seed_settings(db) -> None:
    for key, value in DEFAULT_SETTINGS.items():
        if db.get(AppSetting, key) is None:
            db.add(AppSetting(key=key, value=value, updated_at=utcnow()))


def seed_agents(db) -> None:
    from app.agents.templates import SYSTEM_AGENTS, TEMPLATES

    for spec in SYSTEM_AGENTS:
        if db.scalar(select(Agent).where(Agent.slug == spec["slug"])) is not None:
            continue  # never overwrite user edits
        db.add(
            Agent(
                slug=spec["slug"],
                name=spec["name"],
                template=spec["template"],
                role=spec["role"],
                description=spec["description"],
                instructions=spec["instructions"],
                tools=list(TEMPLATES[spec["template"]]["default_tools"]),
                allowed_workflows=spec["allowed_workflows"],
                max_steps=spec["max_steps"],
                is_system=True,
                enabled=True,
            )
        )


def run_bootstrap(setup_checkpointer: bool = True) -> None:
    from app.services.approvals import seed_rules

    with session_scope() as db:
        seed_settings(db)
        seed_rules(db)
        seed_agents(db)
    if setup_checkpointer:
        from app.agents.runtime import setup_checkpointer as _setup

        _setup()
    log.info("bootstrap complete")
