"""Delivers stored events to subscribed n8n workflows and outbound webhooks."""
import json
import logging
import uuid
from datetime import timedelta

import httpx
from sqlalchemy import select

from app.core.security import sign_payload
from app.db.base import utcnow
from app.db.session import session_scope
from app.models import Event, EventSubscription
from app.services.integrations import get_integration, log_integration

log = logging.getLogger(__name__)


def _matches(filter_: dict, payload: dict) -> bool:
    return all(payload.get(k) == v for k, v in (filter_ or {}).items())


def dispatch(event_id: uuid.UUID) -> None:
    from app.services.workflows import WorkflowError, trigger_workflow

    with session_scope() as db:
        ev = db.get(Event, event_id)
        if ev is None:
            return
        done = {d.get("target") for d in (ev.dispatched_to or []) if d.get("ok")}
        results = list(ev.dispatched_to or [])
        subs = db.scalars(select(EventSubscription).where(EventSubscription.event_type == ev.type, EventSubscription.enabled.is_(True))).all()
        for sub in subs:
            target = f"workflow:{sub.workflow_id}"
            if target in done or not _matches(sub.filter, ev.payload):
                continue
            try:
                execution = trigger_workflow(db, sub.workflow, {"event": {"id": str(ev.id), "type": ev.type, "payload": ev.payload, "created_at": ev.created_at.isoformat()}}, source="event")
                results.append({"target": target, "ok": True, "execution_id": str(execution.id), "at": utcnow().isoformat()})
            except WorkflowError as exc:
                results.append({"target": target, "ok": False, "error": str(exc)[:300], "at": utcnow().isoformat()})

        webhook = get_integration(db, "webhook")
        urls = webhook.config.get("outbound_urls") or []
        allowed_events = webhook.config.get("events") or []
        if webhook.enabled and urls and (not allowed_events or ev.type in allowed_events):
            body = json.dumps({"id": str(ev.id), "type": ev.type, "payload": ev.payload, "created_at": ev.created_at.isoformat()}, default=str).encode()
            secret = webhook.secrets.get("signing_secret", "")
            for url in urls:
                target = f"webhook:{url}"
                if target in done:
                    continue
                try:
                    r = httpx.post(url, content=body, headers={"Content-Type": "application/json", **(sign_payload(body, secret) if secret else {})}, timeout=10)
                    ok = r.status_code < 400
                    results.append({"target": target, "ok": ok, "status": r.status_code, "at": utcnow().isoformat()})
                    log_integration(db, "webhook", f"event:{ev.type}", ok, f"{url} HTTP {r.status_code}")
                except httpx.HTTPError as exc:
                    results.append({"target": target, "ok": False, "error": exc.__class__.__name__, "at": utcnow().isoformat()})
                    log_integration(db, "webhook", f"event:{ev.type}", False, f"{url}: {exc.__class__.__name__}")
        ev.dispatched_to = results


def retry_failed() -> int:
    """Re-dispatches recent events whose delivery failed (at most 5 attempts per target)."""
    count = 0
    with session_scope() as db:
        since = utcnow() - timedelta(hours=6)
        events = db.scalars(select(Event).where(Event.created_at >= since)).all()
        ids = []
        for ev in events:
            entries = ev.dispatched_to or []
            failed = {d["target"] for d in entries if not d.get("ok")}
            ok = {d["target"] for d in entries if d.get("ok")}
            pending = failed - ok
            if pending and all(sum(1 for d in entries if d["target"] == t) < 5 for t in pending):
                ids.append(ev.id)
    for event_id in ids:
        try:
            dispatch(event_id)
            count += 1
        except Exception:
            log.exception("retry dispatch failed for %s", event_id)
    return count
