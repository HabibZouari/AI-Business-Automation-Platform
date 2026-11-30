"""Event bus.

`emit_event` persists the event, then (after commit) publishes it to browsers and
dispatches it to every n8n workflow subscribed to its type.
"""
import logging
from typing import Any

from sqlalchemy.orm import Session

from app.db.base import utcnow
from app.db.hooks import on_commit
from app.models import Event
from app.services import realtime

log = logging.getLogger(__name__)

EVENT_TYPES = {
    "email.received": "An email was received through n8n intake",
    "email.analyzed": "The email agent finished analysing an email",
    "document.uploaded": "A document was uploaded",
    "document.processed": "Document extraction and validation finished",
    "document.reviewed": "A human approved or rejected a document",
    "approval.requested": "An action is waiting for human approval",
    "approval.decided": "An approval was approved or rejected",
    "agent_run.completed": "An agent run completed",
    "agent_run.failed": "An agent run failed",
    "workflow_execution.failed": "An n8n workflow execution failed",
    "anomaly.detected": "Anomaly detection flagged an unusual metric",
    "report.generated": "A business report was generated",
    "task.created": "A task was created",
}


def emit_event(db: Session, type_: str, payload: dict[str, Any], source: str = "nexus") -> Event:
    ev = Event(created_at=utcnow(), type=type_, source=source, payload=payload, dispatched_to=[])
    db.add(ev)
    db.flush()
    event_id = str(ev.id)

    def _after():
        realtime.publish("event", {"id": event_id, "type": type_, "payload": payload, "source": source})
        from app.workers.tasks import dispatch_event

        dispatch_event.delay(event_id)

    on_commit(db, _after)
    return ev
