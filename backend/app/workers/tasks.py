"""Celery tasks. Task bodies are thin: they delegate to services so logic stays testable."""
import logging
import uuid

from app.workers.celery_app import celery_app

log = logging.getLogger("nexus.worker")


@celery_app.task(name="nexus.system.ping")
def ping() -> str:
    return "pong"


# --- agents ---------------------------------------------------------------------------------


@celery_app.task(name="nexus.agents.execute", bind=True, max_retries=3)
def execute_agent_run(self, run_id: str) -> str:
    from app.agents.runtime import TransientRunError, execute_run, mark_failed

    try:
        return execute_run(uuid.UUID(run_id))
    except TransientRunError as exc:
        if self.request.retries >= self.max_retries:
            mark_failed(uuid.UUID(run_id), f"Gave up after retries: {exc}")
            return "failed"
        raise self.retry(exc=exc, countdown=min(300, 15 * (2 ** self.request.retries)))


@celery_app.task(name="nexus.agents.resume", bind=True, max_retries=5)
def resume_agent_run(self, run_id: str, approval_id: str) -> str:
    from app.agents.runtime import TransientRunError, execute_run, mark_failed

    try:
        return execute_run(uuid.UUID(run_id), resume_approval_id=uuid.UUID(approval_id))
    except TransientRunError as exc:
        if self.request.retries >= self.max_retries:
            mark_failed(uuid.UUID(run_id), f"Gave up resuming after retries: {exc}")
            return "failed"
        raise self.retry(exc=exc, countdown=min(300, 10 * (2 ** self.request.retries)))


@celery_app.task(name="nexus.agents.callback", bind=True, max_retries=6)
def deliver_run_callback(self, run_id: str, payload: dict) -> None:
    from app.agents.runtime import deliver_callback

    try:
        deliver_callback(uuid.UUID(run_id), payload)
    except Exception as exc:
        raise self.retry(exc=exc, countdown=min(600, 10 * (2 ** self.request.retries)))


# --- approvals ------------------------------------------------------------------------------


@celery_app.task(name="nexus.approvals.execute", bind=True, max_retries=3)
def execute_approved_action(self, approval_id: str) -> None:
    from app.services.approval_actions import execute

    try:
        execute(uuid.UUID(approval_id))
    except Exception as exc:
        raise self.retry(exc=exc, countdown=30 * (2 ** self.request.retries))


@celery_app.task(name="nexus.approvals.expire")
def expire_approvals() -> int:
    from app.db.session import session_scope
    from app.services.approvals import expire_stale

    with session_scope() as db:
        return expire_stale(db)


# --- events & workflows ---------------------------------------------------------------------


@celery_app.task(name="nexus.events.dispatch", bind=True, max_retries=5)
def dispatch_event(self, event_id: str) -> None:
    from app.services.event_dispatch import dispatch

    try:
        dispatch(uuid.UUID(event_id))
    except Exception as exc:
        raise self.retry(exc=exc, countdown=min(600, 15 * (2 ** self.request.retries)))


@celery_app.task(name="nexus.events.retry_failed_dispatch")
def retry_failed_dispatch() -> int:
    from app.services.event_dispatch import retry_failed

    return retry_failed()


@celery_app.task(name="nexus.n8n.sync")
def sync_n8n() -> dict:
    from app.services.workflows import sync_all

    return sync_all()


@celery_app.task(name="nexus.n8n.poll_running")
def poll_running_executions() -> int:
    from app.services.workflows import poll_running

    return poll_running()


@celery_app.task(name="nexus.schedules.tick")
def schedules_tick() -> int:
    from app.services.schedules import tick

    return tick()


# --- documents & knowledge ------------------------------------------------------------------


@celery_app.task(name="nexus.documents.process", bind=True, max_retries=2)
def process_document(self, document_id: str) -> str:
    from app.services.documents import process

    return process(uuid.UUID(document_id))


@celery_app.task(name="nexus.knowledge.ingest", bind=True, max_retries=2)
def ingest_knowledge_source(self, source_id: str) -> str:
    from app.db.session import session_scope
    from app.models import KnowledgeSource
    from app.services.knowledge import ingest_source

    with session_scope() as db:
        source = db.get(KnowledgeSource, uuid.UUID(source_id))
        if source is None:
            return "missing"
        try:
            ingest_source(db, source)
        except Exception as exc:
            log.exception("ingestion failed for %s", source_id)
            source.status = "failed"
            source.error = f"{exc.__class__.__name__}: {str(exc)[:500]}"
        status = source.status
    from app.services import realtime

    realtime.publish("knowledge", {"source_id": source_id, "status": status})
    return status


# --- analytics & reports --------------------------------------------------------------------


@celery_app.task(name="nexus.analytics.anomaly_scan")
def anomaly_scan() -> int:
    from app.services.anomalies import scan_and_emit

    return scan_and_emit()
