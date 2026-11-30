from datetime import timedelta

from app.db.base import utcnow
from app.db.session import session_scope
from app.models import EmailMessage
from app.services.anomalies import detect


def _emails(days_ago: int, count: int) -> None:
    with session_scope() as db:
        for i in range(count):
            db.add(EmailMessage(from_address="a@b.io", subject=f"m{days_ago}-{i}", received_at=utcnow() - timedelta(days=days_ago, minutes=i)))


def test_fresh_install_reports_no_anomalies(client):
    _emails(0, 5)  # only today's activity: there is no history to compare with
    with session_scope() as db:
        assert detect(db, metric_keys=["emails_received"]) == []


def test_flat_history_is_not_called_anomalous(client):
    for d in range(1, 15):
        _emails(d, 3)
    _emails(0, 3)
    with session_scope() as db:
        assert detect(db, metric_keys=["emails_received"]) == []


def test_real_spike_is_detected(client):
    pattern = [3, 4, 2, 3, 5, 3, 4, 2, 3, 4, 3, 5, 2, 4]
    for d, n in enumerate(pattern, start=1):
        _emails(d, n)
    _emails(0, 25)
    with session_scope() as db:
        found = detect(db, metric_keys=["emails_received"])
    assert len(found) == 1 and found[0]["value"] == 25 and found[0]["direction"] == "up"
    assert isinstance(found[0]["z_score"], float) and found[0]["z_score"] > 2.5
