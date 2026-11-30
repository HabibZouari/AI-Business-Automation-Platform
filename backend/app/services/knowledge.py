"""Knowledge base: ingestion (extract → chunk → embed → pgvector) and hybrid retrieval.

Retrieval combines semantic search (pgvector cosine distance) and PostgreSQL full-text
search with Reciprocal Rank Fusion. If no embedding provider is configured, keyword search
still works and sources are marked `partial` so the UI can explain why.

Authorization: callers pass the collection ids an agent/user may read; the SQL filters on
them, so an agent can never retrieve chunks from collections it is not assigned.
"""
import logging
import re
import uuid
from pathlib import Path
from typing import Iterable, Optional

from sqlalchemy import delete, func, select, text
from sqlalchemy.orm import Session

from app.db.base import utcnow
from app.models import KnowledgeChunk, KnowledgeCollection, KnowledgeSource
from app.services.llm import LLMConfig, embed_texts, embeddings_available, load_llm_config
from app.services.text_extraction import extract_text

log = logging.getLogger(__name__)

CHUNK_SIZE = 1200
CHUNK_OVERLAP = 200


def chunk_text(content: str, size: int = CHUNK_SIZE, overlap: int = CHUNK_OVERLAP) -> list[str]:
    """Paragraph-aware chunking with character overlap."""
    content = re.sub(r"[ \t]+", " ", content).strip()
    if not content:
        return []
    paragraphs = [p.strip() for p in re.split(r"\n\s*\n", content) if p.strip()]
    chunks: list[str] = []
    current = ""
    for para in paragraphs:
        while len(para) > size:  # split very long paragraphs on sentence boundaries
            cut = para.rfind(". ", 0, size)
            cut = cut + 1 if cut > size // 2 else size
            pieces = para[:cut].strip()
            if current:
                chunks.append(current)
                current = ""
            chunks.append(pieces)
            para = para[max(0, cut - overlap):].strip()
        if len(current) + len(para) + 2 <= size:
            current = f"{current}\n\n{para}" if current else para
        else:
            if current:
                chunks.append(current)
            tail = current[-overlap:] if current else ""
            current = f"{tail}\n\n{para}".strip() if tail else para
    if current:
        chunks.append(current)
    return chunks


def ingest_source(db: Session, source: KnowledgeSource, raw_text: Optional[str] = None) -> None:
    """Extracts, chunks and embeds one source. Idempotent: replaces existing chunks."""
    source.status = "processing"
    source.error = None
    db.flush()
    if raw_text is None:
        data = Path(source.storage_path).read_bytes()
        result = extract_text(data, source.filename or "")
        raw_text = result.text
        source.mime_type = result.mime_type
    chunks = chunk_text(raw_text)
    db.execute(delete(KnowledgeChunk).where(KnowledgeChunk.source_id == source.id))
    rows = [
        KnowledgeChunk(
            source_id=source.id,
            collection_id=source.collection_id,
            chunk_index=i,
            content=c,
            token_estimate=len(c) // 4,
            meta={"title": source.title},
        )
        for i, c in enumerate(chunks)
    ]
    db.add_all(rows)
    source.chunk_count = len(rows)
    source.char_count = len(raw_text)
    db.flush()
    cfg = load_llm_config(db)
    embedded = 0
    if rows and embeddings_available(cfg):
        try:
            vectors = embed_texts(cfg, [r.content for r in rows])
            for row, vec in zip(rows, vectors):
                row.embedding = vec
                row.embedding_model = cfg.embedding_model
            embedded = len(rows)
        except Exception as exc:
            log.warning("embedding failed for source %s: %s", source.id, exc)
            source.error = f"Embeddings unavailable ({exc.__class__.__name__}); keyword search only."
    elif rows:
        source.error = "No embedding provider configured; keyword search only."
    source.embedded_count = embedded
    source.status = "ready" if embedded == len(rows) else "partial"
    if not rows:
        source.status = "failed"
        source.error = "No text could be extracted from this source."


def search(
    db: Session,
    query: str,
    collection_ids: Iterable[uuid.UUID],
    top_k: int = 5,
    cfg: Optional[LLMConfig] = None,
) -> list[dict]:
    collection_ids = list(collection_ids)
    if not collection_ids or not query.strip():
        return []
    top_k = max(1, min(top_k, 20))
    candidates = top_k * 4
    ranked: dict[uuid.UUID, dict] = {}

    # --- keyword (full-text) ---
    ts_query = func.websearch_to_tsquery("english", query)
    kw_rows = db.execute(
        select(KnowledgeChunk.id, func.ts_rank_cd(KnowledgeChunk.tsv, ts_query).label("rank"))
        .where(KnowledgeChunk.collection_id.in_(collection_ids), KnowledgeChunk.tsv.op("@@")(ts_query))
        .order_by(text("rank DESC"))
        .limit(candidates)
    ).all()
    for pos, row in enumerate(kw_rows):
        ranked.setdefault(row.id, {"rrf": 0.0, "keyword_rank": None, "semantic_distance": None})
        ranked[row.id]["rrf"] += 1.0 / (60 + pos + 1)
        ranked[row.id]["keyword_rank"] = pos + 1

    # --- semantic (pgvector) ---
    cfg = cfg or load_llm_config(db)
    if embeddings_available(cfg):
        try:
            qvec = embed_texts(cfg, [query])[0]
            distance = KnowledgeChunk.embedding.cosine_distance(qvec)
            sem_rows = db.execute(
                select(KnowledgeChunk.id, distance.label("distance"))
                .where(
                    KnowledgeChunk.collection_id.in_(collection_ids),
                    KnowledgeChunk.embedding.is_not(None),
                    KnowledgeChunk.embedding_model == cfg.embedding_model,
                )
                .order_by(distance)
                .limit(candidates)
            ).all()
            for pos, row in enumerate(sem_rows):
                ranked.setdefault(row.id, {"rrf": 0.0, "keyword_rank": None, "semantic_distance": None})
                ranked[row.id]["rrf"] += 1.0 / (60 + pos + 1)
                ranked[row.id]["semantic_distance"] = round(float(row.distance), 4)
        except Exception as exc:
            log.warning("semantic search unavailable: %s", exc)

    best = sorted(ranked.items(), key=lambda kv: kv[1]["rrf"], reverse=True)[:top_k]
    if not best:
        return []
    chunks = {
        c.id: c
        for c in db.scalars(select(KnowledgeChunk).where(KnowledgeChunk.id.in_([b[0] for b in best])))
    }
    sources = {
        s.id: s
        for s in db.scalars(select(KnowledgeSource).where(KnowledgeSource.id.in_({c.source_id for c in chunks.values()})))
    }
    collections = {c.id: c.name for c in db.scalars(select(KnowledgeCollection).where(KnowledgeCollection.id.in_(collection_ids)))}
    results = []
    for chunk_id, score in best:
        c = chunks[chunk_id]
        s = sources.get(c.source_id)
        results.append(
            {
                "chunk_id": str(c.id),
                "source_id": str(c.source_id),
                "source_title": s.title if s else "unknown",
                "collection": collections.get(c.collection_id),
                "chunk_index": c.chunk_index,
                "content": c.content,
                "score": round(score["rrf"], 5),
                "keyword_rank": score["keyword_rank"],
                "semantic_distance": score["semantic_distance"],
                "citation": f"{s.title if s else 'source'}#{c.chunk_index + 1}",
            }
        )
    return results


def refresh_source_stats(db: Session, source: KnowledgeSource) -> None:
    source.updated_at = utcnow()
