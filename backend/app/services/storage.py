"""Upload storage outside the web root, with random file names and size limits."""
import hashlib
import uuid
from pathlib import Path

from fastapi import HTTPException, UploadFile

from app.core.config import settings


async def read_upload(file: UploadFile) -> bytes:
    limit = settings.max_upload_mb * 1024 * 1024
    data = await file.read(limit + 1)
    if len(data) > limit:
        raise HTTPException(413, f"File exceeds the {settings.max_upload_mb} MB limit")
    if not data:
        raise HTTPException(400, "Empty file")
    return data


def save_bytes(data: bytes, subdir: str) -> tuple[str, str]:
    """Returns (storage_path, sha256)."""
    folder = Path(settings.upload_dir) / subdir
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / uuid.uuid4().hex
    path.write_bytes(data)
    return str(path), hashlib.sha256(data).hexdigest()


def safe_filename(name: str | None) -> str:
    name = (name or "upload").replace("\\", "/").split("/")[-1]
    cleaned = "".join(ch for ch in name if ch.isalnum() or ch in "._- ()").strip()
    return cleaned[:200] or "upload"
