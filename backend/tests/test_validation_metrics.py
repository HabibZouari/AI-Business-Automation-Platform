from datetime import timedelta

from app.db.base import utcnow
from app.db.session import session_scope
from app.models import AgentRun, Agent, EmailMessage
from app.services import metrics
from app.services.document_validation import has_errors, validate
from sqlalchemy import select


def test_invoice_validation_detects_problems():
    data = {
        "invoice_number": "INV-1",
        "vendor_name": "Acme",
        "issue_date": "2026-03-10",
        "due_date": "2026-03-01",
        "currency": "USD",
        "subtotal": 100.0,
        "tax": 20.0,
        "total": 125.0,
        "line_items": [{"description": "A", "quantity": 2, "unit_price": 30, "amount": 60}, {"description": "B", "amount": 30}],
    }
    issues = validate("invoice", data)
    fields = {(i["field"], i["severity"]) for i in issues}
    assert ("total", "error") in fields  # 100 + 20 != 125
    assert ("line_items", "error") in fields  # 90 != 100
    assert ("due_date", "error") in fields  # due before issue
    assert has_errors(issues)


def test_valid_invoice_has_no_errors():
    data = {"invoice_number": "INV-2", "vendor_name": "Acme", "issue_date": "2026-01-01", "due_date": "2099-01-31", "currency": "EUR", "subtotal": 100, "tax": 20, "total": 120, "line_items": [{"description": "A", "quantity": 1, "unit_price": 100, "amount": 100}]}
    assert not has_errors(validate("invoice", data))


def test_missing_required_fields():
    issues = validate("invoice", {"vendor_name": "Acme"})
    missing = {i["field"] for i in issues if "missing" in i["message"]}
    assert {"invoice_number", "issue_date", "total", "currency"} <= missing


def test_metrics_compute_real_counts_and_ratios(client):
    now = utcnow()
    with session_scope() as db:
        agent = db.scalar(select(Agent).where(Agent.slug == "operations-agent"))
        for status in ("completed", "completed", "completed", "failed"):
            db.add(AgentRun(agent_id=agent.id, status=status, trigger="manual", input={}, started_at=now - timedelta(seconds=10), finished_at=now))
        db.add(EmailMessage(from_address="a@b.c", subject="x", received_at=now, priority="urgent", category="support"))
    with session_scope() as db:
        start, end = metrics.to_range(None, None)
        assert metrics.compute(db, "agent_runs", start, end)["value"] == 4
        assert metrics.compute(db, "agent_success_rate", start, end)["value"] == 75.0
        assert metrics.compute(db, "emails_urgent", start, end)["value"] == 1
        assert metrics.compute(db, "emails_by_category", start, end)["breakdown"] == {"support": 1}
        series = metrics.timeseries(db, "agent_runs", start, end)
        assert sum(p["value"] for p in series) == 4 and len(series) >= 30
        assert metrics.compute(db, "workflow_success_rate", start, end)["value"] is None  # no data → no fake number
