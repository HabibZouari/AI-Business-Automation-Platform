"""Celery tasks. Task bodies delegate to services so logic stays testable."""
import logging

from app.workers.celery_app import celery_app

log = logging.getLogger("nexus.worker")


@celery_app.task(name="nexus.system.ping")
def ping() -> str:
    return "pong"
