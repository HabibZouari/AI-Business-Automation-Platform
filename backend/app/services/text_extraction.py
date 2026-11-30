"""Text extraction for uploaded files (untrusted input).

* PDF: embedded text via pypdf; pages with too little text are OCR'd (pdf2image + tesseract).
* DOCX: paragraphs and tables via python-docx.
* Images: OCR.
* Plain text / Markdown / CSV: decoded as UTF-8.
File types are detected from magic bytes, not from the client-supplied name or MIME type.
"""
import io
import logging
from dataclasses import dataclass

log = logging.getLogger(__name__)

MIN_CHARS_PER_PAGE = 40
MAX_OCR_PAGES = 30


@dataclass
class ExtractionResult:
    text: str
    page_count: int
    ocr_used: bool
    mime_type: str


class UnsupportedFile(ValueError):
    pass


def sniff_mime(data: bytes, filename: str = "") -> str:
    head = data[:8]
    if head.startswith(b"%PDF-"):
        return "application/pdf"
    if head.startswith(b"PK\x03\x04"):
        # DOCX is a zip containing word/document.xml
        if b"word/" in data[:4000] or filename.lower().endswith(".docx"):
            return "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
        raise UnsupportedFile("ZIP archives other than DOCX are not supported")
    if head.startswith(b"\x89PNG"):
        return "image/png"
    if head[:3] == b"\xff\xd8\xff":
        return "image/jpeg"
    if head[:4] in (b"II*\x00", b"MM\x00*"):
        return "image/tiff"
    try:
        data[:20000].decode("utf-8")
    except UnicodeDecodeError:
        raise UnsupportedFile("Unsupported file type")
    lower = filename.lower()
    if lower.endswith(".md"):
        return "text/markdown"
    if lower.endswith(".csv"):
        return "text/csv"
    return "text/plain"


def _ocr_image(image) -> str:
    import pytesseract

    return pytesseract.image_to_string(image)


def _extract_pdf(data: bytes) -> ExtractionResult:
    from pypdf import PdfReader

    reader = PdfReader(io.BytesIO(data))
    if reader.is_encrypted:
        try:
            reader.decrypt("")
        except Exception:
            raise UnsupportedFile("Encrypted PDFs are not supported")
    pages = [(p.extract_text() or "").strip() for p in reader.pages]
    ocr_used = False
    weak = [i for i, t in enumerate(pages) if len(t) < MIN_CHARS_PER_PAGE]
    if weak:
        try:
            from pdf2image import convert_from_bytes

            for i in weak[:MAX_OCR_PAGES]:
                images = convert_from_bytes(data, dpi=250, first_page=i + 1, last_page=i + 1)
                if images:
                    text = _ocr_image(images[0]).strip()
                    if len(text) > len(pages[i]):
                        pages[i] = text
                        ocr_used = True
        except Exception as exc:
            log.warning("OCR failed: %s", exc)
    text = "\n\n".join(f"[Page {i + 1}]\n{t}" for i, t in enumerate(pages) if t)
    return ExtractionResult(text=text, page_count=len(pages), ocr_used=ocr_used, mime_type="application/pdf")


def _extract_docx(data: bytes) -> ExtractionResult:
    import docx

    d = docx.Document(io.BytesIO(data))
    parts = [p.text for p in d.paragraphs if p.text.strip()]
    for table in d.tables:
        for row in table.rows:
            cells = [c.text.strip() for c in row.cells]
            if any(cells):
                parts.append(" | ".join(cells))
    return ExtractionResult(
        text="\n".join(parts),
        page_count=1,
        ocr_used=False,
        mime_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    )


def extract_text(data: bytes, filename: str = "") -> ExtractionResult:
    mime = sniff_mime(data, filename)
    if mime == "application/pdf":
        return _extract_pdf(data)
    if mime.endswith("wordprocessingml.document"):
        return _extract_docx(data)
    if mime.startswith("image/"):
        from PIL import Image

        text = _ocr_image(Image.open(io.BytesIO(data)))
        return ExtractionResult(text=text.strip(), page_count=1, ocr_used=True, mime_type=mime)
    return ExtractionResult(text=data.decode("utf-8", errors="replace"), page_count=1, ocr_used=False, mime_type=mime)
