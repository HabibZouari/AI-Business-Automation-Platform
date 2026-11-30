"""Celery application: broker/result backend on Redis, task routing and beat schedule."""
from celery import Celery
from celery.signals import after_setup_logger, after_setup_task_logger

from app.core.config import settings
from app.core.logging import configure_logging

celery_app = Celery("nexus", broker=settings.redis_url, backend=settings.redis_url, include=["app.workers.tasks"])

celery_app.conf.update(
    task_serializer="json",
    result_serializer="json",
    accept_content=["json"],
    timezone="UTC",
    enable_utc=True,
    task_acks_late=True,  # re-deliver if a worker dies mid-task
    task_reject_on_worker_lost=True,
    worker_prefetch_multiplier=1,
    task_default_queue="default",
    task_routes={
        "nexus.agents.*": {"queue": "agents"},
        "nexus.documents.*": {"queue": "documents"},
        "nexus.knowledge.*": {"queue": "documents"},
    },
    result_expires=3600,
    broker_connection_retry_on_startup=True,
    beat_schedule={
        "n8n-sync": {"task": "nexus.n8n.sync", "schedule": float(settings.n8n_sync_interval_seconds)},
        "n8n-poll-running": {"task": "nexus.n8n.poll_running", "schedule": 15.0},
        "schedules-tick": {"task": "nexus.schedules.tick", "schedule": 30.0},
        "approvals-expire": {"task": "nexus.approvals.expire", "schedule": 300.0},
        "anomaly-scan": {"task": "nexus.analytics.anomaly_scan", "schedule": 3600.0},
        "event-retry": {"task": "nexus.events.retry_failed_dispatch", "schedule": 120.0},
    },
)


@after_setup_logger.connect
@after_setup_task_logger.connect
def _setup_logging(logger, *args, **kwargs):
    configure_logging(settings.log_level)
