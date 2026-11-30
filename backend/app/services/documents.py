"""Document Intelligence pipeline (runs in Celery workers).

upload → text extraction / OCR → Document Agent (classify → extract → validate) →
persist results → emit `document.processed` (n8n routes approvals) → human review.
"""
import logging
import time
import uuid
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.agents import runtime
from app.db.base import utcnow
from app.db.session import session_scope
from app.models import Agent, Approval, Document, EventSubscription
from app.services import approvals as approval_svc
from app.services import realtime
from app.services.document_validation import has_errors
from app.services.events import emit_event
from app.services.notifications import notify
from app.services.text_extraction import extract_text

log = logging.getLogger(__name__)


def process(document_id: uuid.UUID) -> str:
    started = time.perf_counter()
    with session_scope() as db:
        doc = db.get(Document, document_id)
        if doc is None:
            return "missing"
        doc.status = "processing"
        doc.processing_error = None
        path, filename = doc.storage_path, doc.filename
    realtime.publish("document", {"id": str(document_id), "status": "processing"})
    try:
        result = extract_text(Path(path).read_bytes(), filename)
    except Exception as exc:
        mark_document_failed(document_id, f"Text extraction failed: {exc}")
        return "failed"
    with session_scope() as db:
        doc = db.get(Document, document_id)
        doc.text = result.text
        doc.page_count = result.page_count
        doc.ocr_used = result.ocr_used
        doc.mime_type = result.mime_type
        if len(result.text.strip()) < 20:
            doc.status = "failed"
            doc.processing_error = "No readable text found in the document (even after OCR)."
            return "failed"
        agent = db.scalar(select(Agent).where(Agent.slug == "document-agent"))
        if agent is None or not agent.enabled:
            doc.status = "needs_review"
            doc.processing_error = "Document Intelligence Agent is disabled; text extracted only."
            return "needs_review"
        run = runtime.start_run(db, agent, {"document_id": str(document_id), "started_at": started}, trigger="event", enqueue=False)
        doc.agent_run_id = run.id
        run_id = run.id
    # Executes inline in this worker; the completion hook persists the results.
    status = runtime.execute_run(run_id, raise_transient=False)
    with session_scope() as db:
        doc = db.get(Document, document_id)
        doc.processing_ms = int((time.perf_counter() - started) * 1000)
        final_status = doc.status
    realtime.publish("document", {"id": str(document_id), "status": final_status})
    return status


def _approval_params(doc: Document) -> dict:
    data = doc.extracted_data or {}
    return {"doc_type": doc.doc_type, "total": data.get("total"), "currency": data.get("currency"), "has_errors": has_errors(doc.validation_issues or [])}


def apply_document_result(document_id: uuid.UUID, run_id: uuid.UUID, output: dict) -> None:
    with session_scope() as db:
        doc = db.get(Document, document_id)
        if doc is None:
            return
        classification = output.get("classification") or {}
        doc.doc_type = classification.get("doc_type")
        doc.classification_confidence = classification.get("confidence")
        doc.extracted_data = output.get("extracted") or {}
        doc.validation_issues = output.get("issues") or []
        doc.status = "needs_review" if output.get("has_errors") else "validated"
        doc.processed_at = utcnow()
        params = _approval_params(doc)
        rule = approval_svc.evaluate(db, "approve_document", params)
        payload = {
            "document_id": str(doc.id),
            "filename": doc.filename,
            "doc_type": doc.doc_type,
            "total": params["total"],
            "currency": params["currency"],
            "issue_count": len(doc.validation_issues),
            "has_errors": params["has_errors"],
            "requires_approval": rule is not None,
            "status": doc.status,
        }
        emit_event(db, "document.processed", payload)
        routed_by_n8n = db.scalar(select(EventSubscription).where(EventSubscription.event_type == "document.processed", EventSubscription.enabled.is_(True))) is not None
        if rule is not None and not routed_by_n8n:
            # No n8n routing configured: request approval directly so nothing slips through.
            request_document_approval(db, doc, requested_by="document-agent", reason="Approval rule matched (no n8n routing workflow subscribed).")
        notify(
            db,
            f"Document processed: {doc.filename}",
            f"{(doc.doc_type or 'document').replace('_', ' ').title()} • {len(doc.validation_issues)} validation issue(s)",
            severity="warning" if params["has_errors"] else "success",
            link=f"/documents/{doc.id}",
            source="document-agent",
        )


def mark_document_failed(document_id: uuid.UUID, error: str) -> None:
    with session_scope() as db:
        doc = db.get(Document, document_id)
        if doc and doc.status not in ("approved", "rejected"):
            doc.status = "failed"
            doc.processing_error = error[:4000]
    realtime.publish("document", {"id": str(document_id), "status": "failed"})


def _summary(doc: Document) -> str:
    d = doc.extracted_data or {}
    parts = [f"File: {doc.filename}", f"Type: {doc.doc_type}"]
    for key in ("vendor_name", "merchant_name", "supplier_name", "invoice_number", "po_number", "issue_date", "due_date", "date"):
        if d.get(key):
            parts.append(f"{key.replace('_', ' ').title()}: {d[key]}")
    if d.get("total") is not None:
        parts.append(f"Total: {d.get('total')} {d.get('currency') or ''}".strip())
    return "\n".join(parts)


def request_document_approval(db: Session, doc: Document, *, requested_by: str, reason: str = "") -> Approval:
    existing = db.scalar(select(Approval).where(Approval.document_id == doc.id, Approval.status == "pending"))
    if existing:
        return existing
    rule = approval_svc.evaluate(db, "approve_document", _approval_params(doc))
    issues = doc.validation_issues or []
    reasoning = reason or "Document processed by the Document Intelligence Agent."
    if issues:
        reasoning += "\n\nValidation findings:\n" + "\n".join(f"- [{i['severity']}] {i['field']}: {i['message']}" for i in issues)
    else:
        reasoning += "\n\nAll validation checks passed."
    if doc.classification_confidence is not None:
        reasoning += f"\nClassification confidence: {doc.classification_confidence:.0%}."
    return approval_svc.create_approval(
        db,
        action_type="approve_document",
        title=f"Approve {(doc.doc_type or 'document').replace('_', ' ')}: {doc.filename}",
        summary=_summary(doc),
        reasoning=reasoning,
        payload={"document_id": str(doc.id), "extracted_data": doc.extracted_data},
        source_refs=[{"type": "document", "id": str(doc.id), "label": doc.filename}],
        rule=rule,
        risk_level="high" if has_errors(issues) else "medium",
        document_id=doc.id,
        requested_by=requested_by,
    )
