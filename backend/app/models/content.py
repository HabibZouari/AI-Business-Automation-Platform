"""Documents, knowledge base (RAG), datasets and KPIs."""
import uuid
from datetime import datetime
from typing import Optional

from pgvector.sqlalchemy import Vector
from sqlalchemy import Boolean, DateTime, Float, ForeignKey, Index, Integer, String, Text, Computed
from sqlalchemy.dialects.postgresql import JSONB, TSVECTOR
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.config import settings
from app.db.base import Base, Timestamps, UUIDPk


class Document(UUIDPk, Timestamps, Base):
    __tablename__ = "documents"
    filename: Mapped[str] = mapped_column(String(500))
    mime_type: Mapped[str] = mapped_column(String(120))
    size_bytes: Mapped[int] = mapped_column(Integer)
    sha256: Mapped[str] = mapped_column(String(64), index=True)
    storage_path: Mapped[str] = mapped_column(String(1000))
    status: Mapped[str] = mapped_column(String(30), default="uploaded", index=True)
    # uploaded|processing|needs_review|validated|approved|rejected|failed
    doc_type: Mapped[Optional[str]] = mapped_column(String(40), index=True)  # invoice|contract|receipt|purchase_order|other
    classification_confidence: Mapped[Optional[float]] = mapped_column(Float)
    text: Mapped[Optional[str]] = mapped_column(Text)
    page_count: Mapped[Optional[int]] = mapped_column(Integer)
    ocr_used: Mapped[bool] = mapped_column(Boolean, default=False)
    extracted_data: Mapped[dict] = mapped_column(JSONB, default=dict)
    validation_issues: Mapped[list] = mapped_column(JSONB, default=list)  # [{field, severity, message}]
    processing_error: Mapped[Optional[str]] = mapped_column(Text)
    agent_run_id: Mapped[Optional[uuid.UUID]] = mapped_column(ForeignKey("agent_runs.id", ondelete="SET NULL"))
    uploaded_by: Mapped[Optional[uuid.UUID]] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    reviewed_by: Mapped[Optional[uuid.UUID]] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    reviewed_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    review_note: Mapped[Optional[str]] = mapped_column(Text)
    processed_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    processing_ms: Mapped[Optional[int]] = mapped_column(Integer)
    tsv = mapped_column(
        TSVECTOR,
        Computed("to_tsvector('english', coalesce(filename,'') || ' ' || coalesce(text,''))", persisted=True),
    )


Index("ix_documents_tsv", Document.tsv, postgresql_using="gin")


class KnowledgeCollection(UUIDPk, Timestamps, Base):
    __tablename__ = "knowledge_collections"
    name: Mapped[str] = mapped_column(String(200), unique=True)
    description: Mapped[str] = mapped_column(Text, default="")
    sources = relationship("KnowledgeSource", back_populates="collection", cascade="all, delete-orphan", lazy="noload")


class KnowledgeSource(UUIDPk, Timestamps, Base):
    __tablename__ = "knowledge_sources"
    collection_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("knowledge_collections.id", ondelete="CASCADE"), index=True)
    title: Mapped[str] = mapped_column(String(500))
    source_type: Mapped[str] = mapped_column(String(20))  # file|text|url
    filename: Mapped[Optional[str]] = mapped_column(String(500))
    storage_path: Mapped[Optional[str]] = mapped_column(String(1000))
    mime_type: Mapped[Optional[str]] = mapped_column(String(120))
    status: Mapped[str] = mapped_column(String(20), default="pending")  # pending|processing|ready|partial|failed
    error: Mapped[Optional[str]] = mapped_column(Text)
    chunk_count: Mapped[int] = mapped_column(Integer, default=0)
    embedded_count: Mapped[int] = mapped_column(Integer, default=0)
    char_count: Mapped[int] = mapped_column(Integer, default=0)
    collection: Mapped[KnowledgeCollection] = relationship(back_populates="sources")


class KnowledgeChunk(UUIDPk, Base):
    __tablename__ = "knowledge_chunks"
    source_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("knowledge_sources.id", ondelete="CASCADE"), index=True)
    collection_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("knowledge_collections.id", ondelete="CASCADE"), index=True)
    chunk_index: Mapped[int] = mapped_column(Integer)
    content: Mapped[str] = mapped_column(Text)
    token_estimate: Mapped[int] = mapped_column(Integer, default=0)
    embedding = mapped_column(Vector(settings.embedding_store_dim), nullable=True)
    embedding_model: Mapped[Optional[str]] = mapped_column(String(120))
    meta: Mapped[dict] = mapped_column(JSONB, default=dict)
    tsv = mapped_column(TSVECTOR, Computed("to_tsvector('english', content)", persisted=True))


Index("ix_knowledge_chunks_tsv", KnowledgeChunk.tsv, postgresql_using="gin")
Index(
    "ix_knowledge_chunks_embedding",
    KnowledgeChunk.embedding,
    postgresql_using="hnsw",
    postgresql_with={"m": 16, "ef_construction": 64},
    postgresql_ops={"embedding": "vector_cosine_ops"},
)


class Dataset(UUIDPk, Timestamps, Base):
    """Business data uploaded as CSV, used by custom KPIs and the reporting agent."""

    __tablename__ = "datasets"
    name: Mapped[str] = mapped_column(String(200), unique=True)
    description: Mapped[str] = mapped_column(Text, default="")
    columns: Mapped[list] = mapped_column(JSONB, default=list)  # [{name, type: number|date|text}]
    date_column: Mapped[Optional[str]] = mapped_column(String(200))
    row_count: Mapped[int] = mapped_column(Integer, default=0)
    uploaded_by: Mapped[Optional[uuid.UUID]] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))


class DatasetRow(Base):
    __tablename__ = "dataset_rows"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    dataset_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("datasets.id", ondelete="CASCADE"), index=True)
    row_date: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), index=True)
    data: Mapped[dict] = mapped_column(JSONB)


class KPI(UUIDPk, Timestamps, Base):
    __tablename__ = "kpis"
    name: Mapped[str] = mapped_column(String(200))
    description: Mapped[str] = mapped_column(Text, default="")
    source: Mapped[str] = mapped_column(String(20), default="metric")  # metric|dataset
    metric: Mapped[Optional[str]] = mapped_column(String(80))  # catalog metric key when source=metric
    dataset_id: Mapped[Optional[uuid.UUID]] = mapped_column(ForeignKey("datasets.id", ondelete="CASCADE"))
    column: Mapped[Optional[str]] = mapped_column(String(200))
    aggregation: Mapped[str] = mapped_column(String(20), default="sum")  # sum|avg|count|min|max
    unit: Mapped[str] = mapped_column(String(30), default="")
    target: Mapped[Optional[float]] = mapped_column(Float)
    direction: Mapped[str] = mapped_column(String(10), default="up")  # up = higher is better
    position: Mapped[int] = mapped_column(Integer, default=0)
