"""Executes approvals that are not attached to an agent run (e.g. requested by n8n)."""
import logging
import uuid

from sqlalchemy import select

from app.db.base import utcnow
from app.db.session import session_scope
from app.models import Approval, Document, Workflow
from app.services.events import emit_event
from app.services.notifications import notify

log = logging.getLogger(__name__)


def _approve_document(db, approval: Approval) -> dict:
    doc = db.get(Document, approval.document_id) if approval.document_id else None
    if doc is None:
        raise ValueError("document no longer exists")
    doc.status = "approved" if approval.status == "approved" else "rejected"
    doc.reviewed_by = approval.decided_by
    doc.reviewed_at = utcnow()
    doc.review_note = approval.decision_note
    emit_event(db, "document.reviewed", {"document_id": str(doc.id), "status": doc.status, "doc_type": doc.doc_type, "via": "approval"})
    return {"document_id": str(doc.id), "status": doc.status}


def _trigger_workflow(db, approval: Approval) -> dict:
    from app.services.workflows import trigger_workflow

    if approval.status != "approved":
        return {"skipped": True}
    key = approval.payload.get("workflow_key")
    wf = db.scalar(select(Workflow).where((Workflow.key == key) | (Workflow.n8n_workflow_id == key)))
    if wf is None:
        raise ValueError(f"workflow {key} not found")
    execution = trigger_workflow(db, wf, approval.payload.get("payload") or {}, source="approval", user_id=approval.decided_by, skip_policy=True)
    return {"workflow_execution_id": str(execution.id), "n8n_execution_id": execution.n8n_execution_id}


EXECUTORS = {"approve_document": _approve_document, "trigger_workflow": _trigger_workflow}


def execute(approval_id: uuid.UUID) -> None:
    with session_scope() as db:
        approval = db.get(Approval, approval_id)
        if approval is None or approval.status not in ("approved", "rejected") or approval.execution_status:
            return
        executor = EXECUTORS.get(approval.action_type)
        if executor is None:
            approval.execution_status = "executed"
            approval.execution_result = {"note": "No automatic action for this approval type; decision recorded."}
            return
        try:
            approval.execution_result = executor(db, approval)
            approval.execution_status = "executed"
        except Exception as exc:
            log.exception("approval %s execution failed", approval_id)
            approval.execution_status = "failed"
            approval.execution_result = {"error": str(exc)}
            notify(db, f"Approved action failed: {approval.title}", str(exc), severity="critical", link=f"/approvals/{approval.id}")
