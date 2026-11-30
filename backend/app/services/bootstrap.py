"""Idempotent start-up seeding."""
import logging

from sqlalchemy import select

from app.db.base import utcnow
from app.db.session import session_scope
from app.models import AppSetting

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
    "anomaly_detection": {"z_threshold": 2.5, "min_points": 7},
}


def seed_settings(db) -> None:
    for key, value in DEFAULT_SETTINGS.items():
        if db.get(AppSetting, key) is None:
            db.add(AppSetting(key=key, value=value, updated_at=utcnow()))


def run_bootstrap() -> None:
    with session_scope() as db:
        seed_settings(db)
    log.info("bootstrap complete")
