"""Knowledge base & RAG management."""
import uuid
from pathlib import Path
from typing import Optional

from fastapi import APIRouter, File, Form, HTTPException, Request, UploadFile
from pydantic import BaseModel, Field
from sqlalchemy import func, select

from app.api.deps import DB, CurrentUser, Manager, Operator
from app.core.rate_limit import client_ip
from app.db.hooks import on_commit
from app.models import Agent, KnowledgeChunk, KnowledgeCollection, KnowledgeSource
from app.services import knowledge
from app.services.audit import audit
from app.services.llm import embeddings_available, load_llm_config
from app.services.storage import read_upload, safe_filename, save_bytes
from app.services.text_extraction import UnsupportedFile, sniff_mime

router = APIRouter(prefix="/knowledge", tags=["knowledge"])


class CollectionIn(BaseModel):
    name: str = Field(..., min_length=2, max_length=200)
    description: str = Field("", max_length=2000)


class TextSourceIn(BaseModel):
    title: str = Field(..., min_length=2, max_length=500)
    content: str = Field(..., min_length=10, max_length=2_000_000)


class SearchIn(BaseModel):
    query: str = Field(..., min_length=2, max_length=500)
    collection_ids: Optional[list[uuid.UUID]] = None
    agent_id: Optional[uuid.UUID] = None
    top_k: int = Field(5, ge=1, le=20)


def _source_dict(s: KnowledgeSource) -> dict:
    return {
        "id": str(s.id),
        "collection_id": str(s.collection_id),
        "title": s.title,
        "source_type": s.source_type,
        "filename": s.filename,
        "mime_type": s.mime_type,
        "status": s.status,
        "error": s.error,
        "chunk_count": s.chunk_count,
        "embedded_count": s.embedded_count,
        "char_count": s.char_count,
        "created_at": s.created_at,
    }


@router.get("/collections")
def list_collections(db: DB, _: CurrentUser):
    cols = db.scalars(select(KnowledgeCollection).order_by(KnowledgeCollection.name)).all()
    counts = dict(db.execute(select(KnowledgeSource.collection_id, func.count()).group_by(KnowledgeSource.collection_id)).all())
    chunks = dict(db.execute(select(KnowledgeChunk.collection_id, func.count()).group_by(KnowledgeChunk.collection_id)).all())
    agents = db.scalars(select(Agent)).all()
    return [
        {
            "id": str(c.id),
            "name": c.name,
            "description": c.description,
            "source_count": counts.get(c.id, 0),
            "chunk_count": chunks.get(c.id, 0),
            "agents": [{"id": str(a.id), "name": a.name} for a in agents if any(col.id == c.id for col in a.collections)],
            "created_at": c.created_at,
        }
        for c in cols
    ]


@router.post("/collections", status_code=201)
def create_collection(body: CollectionIn, request: Request, db: DB, user: Manager):
    if db.scalar(select(KnowledgeCollection).where(KnowledgeCollection.name == body.name)):
        raise HTTPException(409, "A collection with this name exists")
    col = KnowledgeCollection(name=body.name, description=body.description)
    db.add(col)
    db.flush()
    audit(db, "knowledge.collection.create", user=user, resource_type="collection", resource_id=col.id, ip=client_ip(request))
    db.commit()
    return {"id": str(col.id), "name": col.name, "description": col.description}


@router.patch("/collections/{collection_id}")
def update_collection(collection_id: uuid.UUID, body: CollectionIn, db: DB, user: Manager):
    col = db.get(KnowledgeCollection, collection_id)
    if not col:
        raise HTTPException(404, "Collection not found")
    col.name, col.description = body.name, body.description
    db.commit()
    return {"id": str(col.id), "name": col.name, "description": col.description}


@router.delete("/collections/{collection_id}", status_code=204)
def delete_collection(collection_id: uuid.UUID, request: Request, db: DB, user: Manager):
    col = db.get(KnowledgeCollection, collection_id)
    if not col:
        raise HTTPException(404, "Collection not found")
    paths = [s.storage_path for s in db.scalars(select(KnowledgeSource).where(KnowledgeSource.collection_id == col.id)) if s.storage_path]
    audit(db, "knowledge.collection.delete", user=user, resource_type="collection", resource_id=col.id, details={"name": col.name}, ip=client_ip(request))
    db.delete(col)
    db.commit()
    for p in paths:
        Path(p).unlink(missing_ok=True)


@router.get("/collections/{collection_id}/sources")
def list_sources(collection_id: uuid.UUID, db: DB, _: CurrentUser):
    rows = db.scalars(select(KnowledgeSource).where(KnowledgeSource.collection_id == collection_id).order_by(KnowledgeSource.created_at.desc())).all()
    return [_source_dict(s) for s in rows]


def _enqueue_ingest(db, source_id: uuid.UUID) -> None:
    def _go():
        from app.workers.tasks import ingest_knowledge_source

        ingest_knowledge_source.delay(str(source_id))

    on_commit(db, _go)


@router.post("/collections/{collection_id}/sources", status_code=201)
async def upload_source(collection_id: uuid.UUID, request: Request, db: DB, user: Operator, file: UploadFile = File(...), title: Optional[str] = Form(None)):
    col = db.get(KnowledgeCollection, collection_id)
    if not col:
        raise HTTPException(404, "Collection not found")
    data = await read_upload(file)
    filename = safe_filename(file.filename)
    try:
        mime = sniff_mime(data, filename)
    except UnsupportedFile as exc:
        raise HTTPException(415, str(exc))
    path, _ = save_bytes(data, "knowledge")
    source = KnowledgeSource(collection_id=col.id, title=title or filename, source_type="file", filename=filename, storage_path=path, mime_type=mime, status="pending")
    db.add(source)
    db.flush()
    audit(db, "knowledge.source.upload", user=user, resource_type="knowledge_source", resource_id=source.id, details={"filename": filename}, ip=client_ip(request))
    _enqueue_ingest(db, source.id)
    db.commit()
    return _source_dict(source)


@router.post("/collections/{collection_id}/text", status_code=201)
def add_text_source(collection_id: uuid.UUID, body: TextSourceIn, request: Request, db: DB, user: Operator):
    col = db.get(KnowledgeCollection, collection_id)
    if not col:
        raise HTTPException(404, "Collection not found")
    path, _ = save_bytes(body.content.encode("utf-8"), "knowledge")
    source = KnowledgeSource(collection_id=col.id, title=body.title, source_type="text", filename=f"{safe_filename(body.title)}.txt", storage_path=path, mime_type="text/plain", status="pending")
    db.add(source)
    db.flush()
    audit(db, "knowledge.source.text", user=user, resource_type="knowledge_source", resource_id=source.id, ip=client_ip(request))
    _enqueue_ingest(db, source.id)
    db.commit()
    return _source_dict(source)


@router.post("/sources/{source_id}/reindex", status_code=202)
def reindex_source(source_id: uuid.UUID, db: DB, user: Operator):
    source = db.get(KnowledgeSource, source_id)
    if not source:
        raise HTTPException(404, "Source not found")
    source.status = "pending"
    _enqueue_ingest(db, source.id)
    db.commit()
    return _source_dict(source)


@router.delete("/sources/{source_id}", status_code=204)
def delete_source(source_id: uuid.UUID, request: Request, db: DB, user: Manager):
    source = db.get(KnowledgeSource, source_id)
    if not source:
        raise HTTPException(404, "Source not found")
    path = source.storage_path
    audit(db, "knowledge.source.delete", user=user, resource_type="knowledge_source", resource_id=source.id, details={"title": source.title}, ip=client_ip(request))
    db.delete(source)
    db.commit()
    if path:
        Path(path).unlink(missing_ok=True)


@router.get("/sources/{source_id}/chunks")
def source_chunks(source_id: uuid.UUID, db: DB, _: CurrentUser, limit: int = 50):
    rows = db.scalars(select(KnowledgeChunk).where(KnowledgeChunk.source_id == source_id).order_by(KnowledgeChunk.chunk_index).limit(min(limit, 200))).all()
    return [{"chunk_index": c.chunk_index, "content": c.content, "embedded": c.embedding is not None, "embedding_model": c.embedding_model} for c in rows]


@router.post("/search")
def search(body: SearchIn, db: DB, _: CurrentUser):
    """Retrieval tester. With agent_id, searches exactly what that agent is authorized to read."""
    if body.agent_id:
        agent = db.get(Agent, body.agent_id)
        if not agent:
            raise HTTPException(404, "Agent not found")
        ids = [c.id for c in agent.collections]
    else:
        ids = body.collection_ids or [c.id for c in db.scalars(select(KnowledgeCollection))]
    cfg = load_llm_config(db)
    return {"results": knowledge.search(db, body.query, ids, body.top_k, cfg), "semantic_enabled": embeddings_available(cfg)}
