"""RAG tests: chunking, ingestion, hybrid retrieval, authorization, keyword fallback."""
from sqlalchemy import select

from app.db.session import session_scope
from app.models import Agent, KnowledgeChunk, KnowledgeSource
from app.services.knowledge import chunk_text

REFUND_POLICY = """Refund policy

Customers may request a refund within 30 days of delivery. Damaged goods are replaced free of charge
after the customer sends a photo of the damage.

Refunds are issued to the original payment method within 5 business days."""

HR_HANDBOOK = """Employee handbook

Salaries are paid on the last business day of each month. Performance reviews happen twice a year."""


def test_chunking_respects_size_and_overlap():
    text = "\n\n".join(f"Paragraph {i}. " + ("word " * 80) for i in range(10))
    chunks = chunk_text(text, size=600, overlap=100)
    assert len(chunks) > 3
    assert all(len(c) <= 700 for c in chunks)


def _collection(client, auth, name):
    r = client.post("/api/v1/knowledge/collections", headers=auth, json={"name": name, "description": ""})
    assert r.status_code == 201
    return r.json()["id"]


def test_ingest_and_authorized_search(client, auth, fake_embeddings):
    support = _collection(client, auth, "Support policies")
    hr = _collection(client, auth, "HR")
    r = client.post(f"/api/v1/knowledge/collections/{support}/text", headers=auth, json={"title": "Refund policy", "content": REFUND_POLICY})
    assert r.status_code == 201
    client.post(f"/api/v1/knowledge/collections/{hr}/text", headers=auth, json={"title": "Handbook", "content": HR_HANDBOOK})

    with session_scope() as db:
        sources = db.scalars(select(KnowledgeSource)).all()
        assert all(s.status == "ready" for s in sources), [(s.title, s.status, s.error) for s in sources]
        assert db.scalar(select(KnowledgeChunk).where(KnowledgeChunk.embedding.is_(None))) is None

    # Email agent gets only the support collection.
    with session_scope() as db:
        agent_id = db.scalar(select(Agent.id).where(Agent.slug == "email-agent"))
    client.patch(f"/api/v1/agents/{agent_id}", headers=auth, json={"collection_ids": [support]})

    res = client.post("/api/v1/knowledge/search", headers=auth, json={"query": "damaged goods replacement refund", "agent_id": str(agent_id)}).json()
    assert res["semantic_enabled"] is True
    assert res["results"] and res["results"][0]["source_title"] == "Refund policy"
    assert res["results"][0]["citation"].startswith("Refund policy#")

    res = client.post("/api/v1/knowledge/search", headers=auth, json={"query": "salary paid", "agent_id": str(agent_id)}).json()
    assert all(r["collection"] == "Support policies" for r in res["results"])  # HR never leaks


def test_keyword_search_without_embeddings(client, auth):
    col = _collection(client, auth, "Policies")
    client.post(f"/api/v1/knowledge/collections/{col}/text", headers=auth, json={"title": "Refund policy", "content": REFUND_POLICY})
    with session_scope() as db:
        source = db.scalar(select(KnowledgeSource))
    assert source.status == "partial" and "keyword search only" in source.error
    res = client.post("/api/v1/knowledge/search", headers=auth, json={"query": "refund within 30 days"}).json()
    assert res["semantic_enabled"] is False
    assert res["results"][0]["keyword_rank"] == 1
