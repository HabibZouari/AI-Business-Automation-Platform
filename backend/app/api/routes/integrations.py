"""Integrations & credentials: configure, test connections, view logs.

Secrets are write-only: the API accepts them, stores them encrypted, and only ever returns
whether a secret is set.
"""
import smtplib
from email.message import EmailMessage as MimeEmail
from typing import Any, Optional

import httpx
from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel
from sqlalchemy import select

from app.api.deps import DB, Admin, CurrentUser
from app.core.rate_limit import client_ip
from app.core.security import sign_payload
from app.models import IntegrationLog
from app.services.audit import audit
from app.services.integrations import INTEGRATIONS, Timer, get_integration, public_view, record_check, save_integration

router = APIRouter(prefix="/integrations", tags=["integrations"])


class IntegrationIn(BaseModel):
    config: dict[str, Any] = {}
    # None = keep existing, "" = clear, value = replace
    secrets: dict[str, Optional[str]] = {}
    enabled: bool = True


def _kind(kind: str) -> str:
    if kind not in INTEGRATIONS:
        raise HTTPException(404, "Unknown integration")
    return kind


@router.get("")
def list_integrations(db: DB, _: CurrentUser):
    return [public_view(db, k) for k in INTEGRATIONS]


@router.get("/{kind}")
def get_one(kind: str, db: DB, _: CurrentUser):
    return public_view(db, _kind(kind))


@router.put("/{kind}")
def update(kind: str, body: IntegrationIn, request: Request, db: DB, user: Admin):
    _kind(kind)
    if kind == "openai" and body.config.get("provider") not in (None, "", "openai", "openai_compatible"):
        raise HTTPException(422, "provider must be 'openai' or 'openai_compatible'")
    save_integration(db, kind, body.config, body.secrets, body.enabled)
    audit(
        db,
        "integration.update",
        user=user,
        resource_type="integration",
        resource_id=kind,
        details={"config_keys": sorted(body.config), "secrets_changed": sorted(k for k, v in body.secrets.items() if v is not None)},
        ip=client_ip(request),
    )
    db.commit()
    return public_view(db, kind)


def _test_openai(db) -> str:
    from app.services.llm import load_llm_config, test_connection

    cfg = load_llm_config(db)
    if not cfg.configured:
        raise RuntimeError("Not configured: set an API key (OpenAI) or a base URL (compatible provider).")
    return test_connection(cfg)


def _test_n8n(db) -> str:
    from app.services.n8n import N8nClient

    client = N8nClient.from_db(db)
    return client.test()


def _test_smtp(db) -> str:
    eff = get_integration(db, "smtp")
    c = eff.config
    if not c.get("host"):
        raise RuntimeError("SMTP host is not configured.")
    with smtplib.SMTP(c["host"], int(c.get("port") or 25), timeout=10) as smtp:
        smtp.ehlo()
        if c.get("use_tls"):
            smtp.starttls()
        if c.get("username"):
            smtp.login(c["username"], eff.secrets.get("password", ""))
        msg = MimeEmail()
        msg["From"] = c.get("from_address") or "nexus@localhost"
        msg["To"] = c.get("from_address") or "nexus@localhost"
        msg["Subject"] = "Nexus AI SMTP connection test"
        msg.set_content("This is a test message sent from Nexus AI Integrations.")
        smtp.send_message(msg)
    return f"Connected to {c['host']}:{c.get('port')} and sent a test message to {c.get('from_address')}."


def _test_webhook(db) -> str:
    eff = get_integration(db, "webhook")
    urls = eff.config.get("outbound_urls") or []
    if not urls:
        raise RuntimeError("No outbound URLs configured.")
    secret = eff.secrets.get("signing_secret", "")
    body = b'{"type":"nexus.test","payload":{}}'
    results = []
    for url in urls[:5]:
        headers = {"Content-Type": "application/json", **(sign_payload(body, secret) if secret else {})}
        r = httpx.post(url, content=body, headers=headers, timeout=10)
        results.append(f"{url} → HTTP {r.status_code}")
        if r.status_code >= 400:
            raise RuntimeError("; ".join(results))
    return "; ".join(results)


TESTERS = {"openai": _test_openai, "n8n": _test_n8n, "smtp": _test_smtp, "webhook": _test_webhook}


@router.post("/{kind}/test")
def test(kind: str, request: Request, db: DB, user: Admin):
    _kind(kind)
    with Timer() as t:
        try:
            message = TESTERS[kind](db)
            success = True
        except Exception as exc:
            message = f"{exc.__class__.__name__}: {exc}"
            success = False
    record_check(db, kind, success, message, t.ms)
    audit(db, "integration.test", user=user, resource_type="integration", resource_id=kind, details={"success": success}, ip=client_ip(request))
    db.commit()
    return {"success": success, "message": message, "duration_ms": t.ms, "integration": public_view(db, kind)}


@router.get("/{kind}/logs")
def logs(kind: str, db: DB, _: Admin, limit: int = 50):
    _kind(kind)
    rows = db.scalars(select(IntegrationLog).where(IntegrationLog.integration_kind == kind).order_by(IntegrationLog.created_at.desc()).limit(min(limit, 200))).all()
    return [{"id": str(r.id), "created_at": r.created_at, "action": r.action, "success": r.success, "message": r.message, "duration_ms": r.duration_ms} for r in rows]
