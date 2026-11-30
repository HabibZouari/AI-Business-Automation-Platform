"""Document Intelligence: upload → extraction/OCR → agent → validation → approval → review."""
import io
import uuid

from sqlalchemy import select

from app.agents.schemas import DocumentClassification, InvoiceData, ReceiptData
from app.db.session import session_scope
from app.models import Approval, Document, Event


def _docx_bytes(lines: list[str]) -> bytes:
    import docx

    d = docx.Document()
    for line in lines:
        d.add_paragraph(line)
    buf = io.BytesIO()
    d.save(buf)
    return buf.getvalue()


def _scanned_pdf_bytes(lines: list[str]) -> bytes:
    """Renders text into an image-only PDF (no text layer) so OCR is required."""
    from PIL import Image, ImageDraw, ImageFont

    img = Image.new("RGB", (1700, 900), "white")
    draw = ImageDraw.Draw(img)
    font = ImageFont.load_default(size=44)
    for i, line in enumerate(lines):
        draw.text((80, 80 + i * 90), line, fill="black", font=font)
    buf = io.BytesIO()
    img.save(buf, format="PDF", resolution=200)
    return buf.getvalue()


INVOICE_LINES = ["INVOICE INV-2026-0042", "Vendor: Acme Supplies Ltd", "Date: 2026-11-02  Due: 2026-12-02", "Widgets 10 x 25.00 = 250.00", "Subtotal 250.00  VAT 50.00  Total 300.00 EUR"]


def _invoice(**overrides) -> InvoiceData:
    data = dict(invoice_number="INV-2026-0042", vendor_name="Acme Supplies Ltd", issue_date="2026-11-02", due_date="2099-12-02", currency="EUR", subtotal=250.0, tax=50.0, total=300.0, line_items=[{"description": "Widgets", "quantity": 10, "unit_price": 25.0, "amount": 250.0}])
    data.update(overrides)
    return InvoiceData(**data)


def _upload(client, auth, content: bytes, name: str):
    return client.post("/api/v1/documents", headers=auth, files={"file": (name, content, "application/octet-stream")})


def test_invoice_pipeline_with_approval(client, auth, script):
    script.push(DocumentClassification(doc_type="invoice", confidence=0.97, reasoning="Has invoice number and totals"), _invoice())
    r = _upload(client, auth, _docx_bytes(INVOICE_LINES), "acme-invoice.docx")
    assert r.status_code == 201, r.text
    doc_id = r.json()["id"]
    doc = client.get(f"/api/v1/documents/{doc_id}", headers=auth).json()
    assert doc["status"] == "validated" and doc["doc_type"] == "invoice"
    assert doc["extracted_data"]["total"] == 300.0 and doc["issue_count"] == 0
    assert "INV-2026-0042" in doc["text_excerpt"]
    with session_scope() as db:
        ev = db.scalar(select(Event).where(Event.type == "document.processed"))
        approval = db.scalar(select(Approval).where(Approval.document_id == uuid.UUID(doc_id)))
    assert ev.payload["requires_approval"] is True
    # No n8n routing subscribed in tests -> Nexus requested the approval itself.
    assert approval.status == "pending" and approval.action_type == "approve_document"
    assert "All validation checks passed" in approval.reasoning

    from tests.conftest import make_user

    operator = make_user(client, auth, "operator")
    assert client.post(f"/api/v1/documents/{doc_id}/review", headers=operator, json={"approved": True}).status_code == 403
    r = client.post(f"/api/v1/documents/{doc_id}/review", headers=auth, json={"approved": True, "note": "Matches PO"})
    assert r.status_code == 200
    assert client.get(f"/api/v1/documents/{doc_id}", headers=auth).json()["status"] == "approved"

    # Full-text search finds it.
    hits = client.get("/api/v1/documents/search", headers=auth, params={"q": "Acme widgets"}).json()
    assert hits and hits[0]["id"] == doc_id


def test_validation_errors_and_human_correction(client, auth, script):
    script.push(DocumentClassification(doc_type="invoice", confidence=0.9, reasoning="invoice"), _invoice(total=330.0))
    doc_id = _upload(client, auth, _docx_bytes(INVOICE_LINES), "bad.docx").json()["id"]
    doc = client.get(f"/api/v1/documents/{doc_id}", headers=auth).json()
    assert doc["status"] == "needs_review" and doc["has_errors"]
    data = {**doc["extracted_data"], "total": 300.0}
    r = client.patch(f"/api/v1/documents/{doc_id}/extraction", headers=auth, json={"extracted_data": data})
    assert r.status_code == 200 and r.json()["status"] == "validated" and r.json()["issue_count"] == 0


def test_scanned_pdf_uses_ocr(client, auth, script):
    script.push(DocumentClassification(doc_type="receipt", confidence=0.8, reasoning="receipt"), ReceiptData(merchant_name="Corner Cafe", date="2026-11-20", total=12.5, currency="USD"))
    pdf = _scanned_pdf_bytes(["CORNER CAFE RECEIPT", "Cappuccino 4.50", "Croissant 8.00", "TOTAL 12.50 USD"])
    doc_id = _upload(client, auth, pdf, "receipt.pdf").json()["id"]
    doc = client.get(f"/api/v1/documents/{doc_id}", headers=auth).json()
    assert doc["ocr_used"] is True
    assert "CAFE" in doc["text_excerpt"].upper() and "12.50" in doc["text_excerpt"]
    assert doc["doc_type"] == "receipt"


def test_unsupported_and_empty_uploads_rejected(client, auth):
    assert _upload(client, auth, b"MZ\x90\x00binary", "evil.exe").status_code == 415
    assert _upload(client, auth, b"", "empty.pdf").status_code == 400


def test_processing_fails_gracefully_without_llm(client, auth):
    doc_id = _upload(client, auth, _docx_bytes(INVOICE_LINES), "x.docx").json()["id"]
    doc = client.get(f"/api/v1/documents/{doc_id}", headers=auth).json()
    assert doc["status"] == "failed" and "No AI provider" in (doc["processing_error"] or "")
    with session_scope() as db:
        assert db.get(Document, uuid.UUID(doc_id)).text  # text extraction still happened
