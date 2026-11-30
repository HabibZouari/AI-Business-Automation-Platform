"""Anomaly detection on daily operational metrics (robust z-score vs. trailing window).

A point is anomalous when it deviates from the trailing median by more than `z_threshold`
robust standard deviations (MAD-based). Requires `min_points` days of history; with less
data nothing is reported rather than guessing.
"""
import statistics
from datetime import datetime, timedelta
from typing import Optional

from sqlalchemy.orm import Session

from app.db.base import utcnow
from app.db.session import session_scope
from app.models import Event
from app.services import metrics
from app.services.app_settings import get_setting
from app.services.events import emit_event

WATCHED = ["emails_received", "workflow_executions_failed", "agent_runs_failed", "documents_with_issues", "emails_urgent", "approvals_requested"]


def detect(db: Session, end_date: Optional[datetime] = None, metric_keys: Optional[list[str]] = None) -> list[dict]:
    cfg = get_setting(db, "anomaly_detection") or {}
    threshold = float(cfg.get("z_threshold", 2.5))
    min_points = int(cfg.get("min_points", 7))
    lookback = int(cfg.get("lookback_days", 30))
    end = end_date or utcnow()
    start = end - timedelta(days=lookback)
    found = []
    for key in metric_keys or WATCHED:
        series = metrics.timeseries(db, key, start, end)
        values = [p["value"] or 0 for p in series]
        latest_date, latest = series[-1]["date"], values[-1]
        history = values[:-1]
        # Days before the metric's first activity are "no data yet", not real zeros.
        first_active = next((i for i, v in enumerate(history) if v), None)
        if first_active is None:
            continue  # no history at all: nothing to compare against
        history = history[first_active:]
        if len(history) < min_points:
            continue  # not enough real history to call anything unusual
        median = statistics.median(history)
        mad = statistics.median([abs(v - median) for v in history])
        scale = 1.4826 * mad if mad else statistics.pstdev(history)
        if not scale:
            continue  # no variability in the history: a robust deviation cannot be estimated
        z = (latest - median) / scale
        if abs(z) >= threshold and abs(latest - median) >= 2:
            m = metrics.CATALOG[key]
            found.append(
                {
                    "metric": key,
                    "label": m.label,
                    "date": latest_date,
                    "value": latest,
                    "expected": round(median, 2),
                    "z_score": round(z, 2),
                    "direction": "up" if latest > median else "down",
                    "bad": (latest > median) != m.higher_is_better,
                }
            )
    return found


def scan_and_emit() -> int:
    """Hourly job: emits `anomaly.detected` once per metric per day for adverse anomalies."""
    emitted = 0
    with session_scope() as db:
        for a in detect(db):
            if not a["bad"]:
                continue
            exists = db.query(Event).filter(Event.type == "anomaly.detected", Event.payload["metric"].astext == a["metric"], Event.payload["date"].astext == a["date"]).first()
            if exists:
                continue
            emit_event(db, "anomaly.detected", a)
            emitted += 1
    return emitted
