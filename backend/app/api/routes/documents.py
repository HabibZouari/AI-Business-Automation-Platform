"""Document Intelligence Center."""
import uuid
from pathlib import Path
from typing import Any, Optional

from fastapi import APIRouter, File, HTTPException, Query, Request, UploadFile
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field
from sqlalchemy import func, select

from app.api.deps import DB, CurrentUser, Manager, Operator
from app.core.rate_limit import client_ip
from app.core.security import role_at_least
from app.db.base import utcnow
from app.db.hooks import on_commit
from app.models import AgentRun, Approval, Document
from app.services import approvals as approval_svc
from app.services.audit import audit
from app.services.document_validation import has_errors, validate
from app.services.events import emit_event
from app.services.storage import read_upload, safe_filename, save_bytes
from app.services.text_extraction import UnsupportedFile, sniff_mime

router = APIRouter(prefix="/documents", tags=["documents"])

ALLOWED_MIME = {
    "application/pdf",
    "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    "image/png",
    "image/jpeg",
    "image/tiff",
}


def _doc_dict(d: Document, full: bool = False) -> dict:
    out = {
        "id": str(d.id),
        "filename": d.filename,
        "mime_type": d.mime_type,
        "size_bytes": d.size_bytes,
        "status": d.status,
        "doc_type": d.doc_type,
        "classification_confidence": d.classification_confidence,
        "issue_count": len(d.validation_issues or []),
        "has_errors": has_errors(d.validation_issues or []),
        "ocr_used": d.ocr_used,
        "page_count": d.page_count,
        "processing_error": d.processing_error,
        "created_at": d.created_at,
        "processed_at": d.processed_at,
        "processing_ms": d.processing_ms,
        "total": (d.extracted_data or {}).get("total"),
        "currency": (d.extracted_data or {}).get("currency"),
    }
    if full:
        out.update(
            {
                "extracted_data": d.extracted_data,
                "validation_issues": d.validation_issues,
                "text_excerpt": (d.text or "")[:20000],
                "agent_run_id": str(d.agent_run_id) if d.agent_run_id else None,
                "reviewed_at": d.reviewed_at,
                "review_note": d.review_note,
                "sha256": d.sha256,
            }
        )
    return out


def _enqueue(db, document_id: uuid.UUID) -> None:
    def _go():
        from app.workers.tasks import process_document

        process_document.delay(str(document_id))

    on_commit(db, _go)


@router.post("", status_code=201)
async def upload(request: Request, db: DB, user: Operator, file: UploadFile = File(...)):
    data = await read_upload(file)
    filename = safe_filename(file.filename)
    try:
        mime = sniff_mime(data, filename)
    except UnsupportedFile as exc:
        raise HTTPException(415, str(exc))
    if mime not in ALLOWED_MIME:
        raise HTTPException(415, "Supported formats: PDF, DOCX, PNG, JPEG, TIFF")
    path, sha = save_bytes(data, "documents")
    duplicate = db.scalar(select(Document).where(Document.sha256 == sha).limit(1))
    doc = Document(filename=filename, mime_type=mime, size_bytes=len(data), sha256=sha, storage_path=path, status="uploaded", uploaded_by=user.id)
    db.add(doc)
    db.flush()
    emit_event(db, "document.uploaded", {"document_id": str(doc.id), "filename": filename})
    audit(db, "document.upload", user=user, resource_type="document", resource_id=doc.id, details={"filename": filename, "size": len(data)}, ip=client_ip(request))
    _enqueue(db, doc.id)
    db.commit()
    return {**_doc_dict(doc), "duplicate_of": str(duplicate.id) if duplicate else None}


@router.get("")
def list_documents(
    db: DB,
    _: CurrentUser,
    status: Optional[str] = None,
    doc_type: Optional[str] = None,
    q: Optional[str] = Query(None, max_length=200),
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
):
    stmt = select(Document)
    if status:
        stmt = stmt.where(Document.status.in_(status.split(",")))
    if doc_type:
        stmt = stmt.where(Document.doc_type == doc_type)
    if q:
        ts = func.websearch_to_tsquery("english", q)
        stmt = stmt.where(Document.tsv.op("@@")(ts) | Document.filename.ilike(f"%{q}%"))
    total = db.scalar(select(func.count()).select_from(stmt.subquery()))
    rows = db.scalars(stmt.order_by(Document.created_at.desc()).limit(limit).offset(offset)).all()
    counts = dict(db.execute(select(Document.status, func.count()).group_by(Document.status)).all())
    return {"items": [_doc_dict(d) for d in rows], "total": total, "limit": limit, "offset": offset, "counts": counts}


@router.get("/search")
def search(db: DB, _: CurrentUser, q: str = Query(..., min_length=2, max_length=200), limit: int = Query(20, ge=1, le=50)):
    ts = func.websearch_to_tsquery("english", q)
    rank = func.ts_rank_cd(Document.tsv, ts)
    headline = func.ts_headline("english", func.coalesce(Document.text, ""), ts, "MaxFragments=2, MinWords=5, MaxWords=25, StartSel=<<, StopSel=>>")
    rows = db.execute(select(Document, rank.label("rank"), headline.label("snippet")).where(Document.tsv.op("@@")(ts)).order_by(rank.desc()).limit(limit)).all()
    return [{**_doc_dict(d), "rank": round(float(r), 4), "snippet": s} for d, r, s in rows]


@router.get("/{document_id}")
def get_document(document_id: uuid.UUID, db: DB, _: CurrentUser):
    d = db.get(Document, document_id)
    if not d:
        raise HTTPException(404, "Document not found")
    out = _doc_dict(d, full=True)
    out["approvals"] = [
        {"id": str(a.id), "title": a.title, "status": a.status, "created_at": a.created_at, "decision_note": a.decision_note}
        for a in db.scalars(select(Approval).where(Approval.document_id == d.id).order_by(Approval.created_at.desc()))
    ]
    if d.agent_run_id:
        run = db.get(AgentRun, d.agent_run_id)
        out["run"] = {"id": str(run.id), "status": run.status, "error": run.error, "llm_calls": run.llm_calls} if run else None
    return out


@router.get("/{document_id}/file")
def download(document_id: uuid.UUID, db: DB, _: CurrentUser):
    d = db.get(Document, document_id)
    if not d or not Path(d.storage_path).exists():
        raise HTTPException(404, "File not found")
    return FileResponse(d.storage_path, media_type=d.mime_type, filename=d.filename, content_disposition_type="attachment")


class ExtractionUpdate(BaseModel):
    extracted_data: dict[str, Any]
    doc_type: Optional[str] = Field(None, pattern="^(invoice|contract|receipt|purchase_order|other)$")


@router.patch("/{document_id}/extraction")
def correct_extraction(document_id: uuid.UUID, body: ExtractionUpdate, request: Request, db: DB, user: Operator):
    """Human correction of extracted fields; validation is re-run on the corrected data."""
    d = db.get(Document, document_id)
    if not d:
        raise HTTPException(404, "Document not found")
    if d.status in ("approved", "rejected"):
        raise HTTPException(409, f"Document is already {d.status}")
    if body.doc_type:
        d.doc_type = body.doc_type
    before = d.extracted_data
    d.extracted_data = body.extracted_data
    d.validation_issues = validate(d.doc_type or "other", body.extracted_data)
    d.status = "needs_review" if has_errors(d.validation_issues) else "validated"
    audit(db, "document.correct", user=user, resource_type="document", resource_id=d.id, details={"before": before, "after": body.extracted_data}, ip=client_ip(request))
    db.commit()
    return _doc_dict(d, full=True)


class ReviewIn(BaseModel):
    approved: bool
    note: str = Field("", max_length=2000)


@router.post("/{document_id}/review")
def review(document_id: uuid.UUID, body: ReviewIn, request: Request, db: DB, user: Operator):
    d = db.get(Document, document_id)
    if not d:
        raise HTTPException(404, "Document not found")
    if d.status in ("uploaded", "processing"):
        raise HTTPException(409, "Document is still being processed")
    pending = db.scalar(select(Approval).where(Approval.document_id == d.id, Approval.status == "pending"))
    if pending:
        try:
            approval_svc.decide(db, pending, user, body.approved, body.note)
        except approval_svc.ApprovalError as exc:
            raise HTTPException(403, str(exc))
        # The approval executor applies the status change (after commit).
    else:
        if body.approved and has_errors(d.validation_issues or []):
            raise HTTPException(409, "Fix the validation errors (edit the extracted fields) before approving")
        rule = approval_svc.evaluate(db, "approve_document", {"doc_type": d.doc_type, "total": (d.extracted_data or {}).get("total"), "has_errors": has_errors(d.validation_issues or [])})
        if rule and not role_at_least(user.role, rule.required_role):
            raise HTTPException(403, f"Rule '{rule.name}' requires role '{rule.required_role}'")
        d.status = "approved" if body.approved else "rejected"
        d.reviewed_by = user.id
        d.reviewed_at = utcnow()
        d.review_note = body.note or None
        emit_event(db, "document.reviewed", {"document_id": str(d.id), "status": d.status, "by": user.email})
    audit(db, "document.approve" if body.approved else "document.reject", user=user, resource_type="document", resource_id=d.id, details={"note": body.note}, ip=client_ip(request))
    db.commit()
    return _doc_dict(d, full=True)


@router.post("/{document_id}/reprocess", status_code=202)
def reprocess(document_id: uuid.UUID, request: Request, db: DB, user: Operator):
    d = db.get(Document, document_id)
    if not d:
        raise HTTPException(404, "Document not found")
    if d.status == "processing":
        raise HTTPException(409, "Document is already processing")
    d.status = "uploaded"
    audit(db, "document.reprocess", user=user, resource_type="document", resource_id=d.id, ip=client_ip(request))
    _enqueue(db, d.id)
    db.commit()
    return _doc_dict(d)


@router.delete("/{document_id}", status_code=204)
def delete(document_id: uuid.UUID, request: Request, db: DB, user: Manager):
    d = db.get(Document, document_id)
    if not d:
        raise HTTPException(404, "Document not found")
    path = d.storage_path
    audit(db, "document.delete", user=user, resource_type="document", resource_id=d.id, details={"filename": d.filename}, ip=client_ip(request))
    db.delete(d)
    db.commit()
    Path(path).unlink(missing_ok=True)
