"""Integration configuration and secure credential storage.

Each integration has non-secret `config` and Fernet-encrypted `secrets`. The effective
configuration merges environment defaults with what an admin saved in the UI (UI wins).
Secrets are never returned to clients — only `has_<name>` flags.
"""
import time
from dataclasses import dataclass, field
from typing import Any, Optional

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.security import decrypt_secret, encrypt_secret
from app.db.base import utcnow
from app.models import Integration, IntegrationLog


@dataclass(frozen=True)
class IntegrationDef:
    kind: str
    name: str
    description: str
    config_fields: tuple[str, ...]
    secret_fields: tuple[str, ...]
    defaults: dict = field(default_factory=dict)


def _env_defaults() -> dict[str, dict[str, Any]]:
    return {
        "openai": {
            "config": {
                "provider": settings.llm_provider,
                "base_url": settings.openai_base_url,
                "default_model": settings.llm_default_model,
                "embedding_model": settings.embedding_model,
                "embedding_base_url": settings.embedding_base_url,
            },
            "secrets": {"api_key": settings.openai_api_key},
        },
        "n8n": {
            "config": {
                "base_url": settings.n8n_base_url,
                "webhook_base_url": settings.n8n_webhook_base_url or settings.n8n_base_url,
                "editor_url": "http://localhost:5678",
            },
            "secrets": {"api_key": settings.n8n_api_key},
        },
        "smtp": {
            "config": {
                "host": settings.smtp_host,
                "port": settings.smtp_port,
                "username": settings.smtp_user,
                "from_address": settings.smtp_from,
                "use_tls": settings.smtp_tls,
            },
            "secrets": {"password": settings.smtp_password},
        },
        "webhook": {
            "config": {"outbound_urls": [], "events": []},
            "secrets": {"signing_secret": ""},
        },
    }


INTEGRATIONS: dict[str, IntegrationDef] = {
    "openai": IntegrationDef(
        "openai",
        "AI provider (OpenAI / compatible)",
        "LLM and embedding provider used by all agents. Supports OpenAI and any OpenAI-compatible endpoint (Ollama, vLLM, LM Studio).",
        ("provider", "base_url", "default_model", "embedding_model", "embedding_base_url"),
        ("api_key",),
    ),
    "n8n": IntegrationDef(
        "n8n",
        "n8n automation engine",
        "Workflow execution engine. Nexus manages workflows through the n8n public API and triggers them with signed webhooks.",
        ("base_url", "webhook_base_url", "editor_url"),
        ("api_key",),
    ),
    "smtp": IntegrationDef(
        "smtp",
        "Email (SMTP)",
        "Outgoing email for Nexus notifications (approval requests, alerts). n8n uses its own SMTP credential for workflow emails.",
        ("host", "port", "username", "from_address", "use_tls"),
        ("password",),
    ),
    "webhook": IntegrationDef(
        "webhook",
        "Outbound webhooks",
        "POST signed Nexus events to external systems (HMAC-SHA256 in X-Nexus-Signature).",
        ("outbound_urls", "events"),
        ("signing_secret",),
    ),
}


@dataclass
class EffectiveIntegration:
    kind: str
    config: dict[str, Any]
    secrets: dict[str, str]
    enabled: bool
    status: str
    record: Optional[Integration]


def get_integration(db: Session, kind: str) -> EffectiveIntegration:
    defaults = _env_defaults().get(kind, {"config": {}, "secrets": {}})
    record = db.scalar(select(Integration).where(Integration.kind == kind))
    config = dict(defaults["config"])
    secrets = {k: v for k, v in defaults["secrets"].items() if v}
    enabled = True
    status = "unconfigured"
    if record:
        config.update({k: v for k, v in (record.config or {}).items() if v not in (None, "")})
        for name, token in (record.secrets_encrypted or {}).items():
            value = decrypt_secret(token)
            if value:
                secrets[name] = value
        enabled = record.enabled
        status = record.status
    return EffectiveIntegration(kind, config, secrets, enabled, status, record)


def save_integration(db: Session, kind: str, config: dict[str, Any], secrets: dict[str, Optional[str]], enabled: bool = True) -> Integration:
    definition = INTEGRATIONS[kind]
    record = db.scalar(select(Integration).where(Integration.kind == kind))
    if record is None:
        record = Integration(kind=kind, name=definition.name, config={}, secrets_encrypted={})
        db.add(record)
        db.flush()
    record.config = {k: v for k, v in config.items() if k in definition.config_fields}
    stored = dict(record.secrets_encrypted or {})
    for name, value in secrets.items():
        if name not in definition.secret_fields:
            continue
        if value is None:
            continue  # unchanged
        if value == "":
            stored.pop(name, None)  # explicit clear
        else:
            stored[name] = encrypt_secret(value)
    record.secrets_encrypted = stored
    record.enabled = enabled
    record.status = "unknown"
    return record


def public_view(db: Session, kind: str) -> dict[str, Any]:
    eff = get_integration(db, kind)
    definition = INTEGRATIONS[kind]
    rec = eff.record
    return {
        "kind": kind,
        "name": definition.name,
        "description": definition.description,
        "enabled": eff.enabled,
        "status": eff.status,
        "config": {k: eff.config.get(k) for k in definition.config_fields},
        "secrets": {f"has_{s}": bool(eff.secrets.get(s)) for s in definition.secret_fields},
        "secret_sources": {
            s: ("database" if rec and s in (rec.secrets_encrypted or {}) else ("environment" if eff.secrets.get(s) else None))
            for s in definition.secret_fields
        },
        "last_checked_at": rec.last_checked_at if rec else None,
        "last_error": rec.last_error if rec else None,
    }


def record_check(db: Session, kind: str, success: bool, message: str, duration_ms: int, action: str = "test") -> None:
    record = db.scalar(select(Integration).where(Integration.kind == kind))
    if record is None:
        record = Integration(kind=kind, name=INTEGRATIONS[kind].name, config={}, secrets_encrypted={})
        db.add(record)
        db.flush()
    record.status = "connected" if success else "error"
    record.last_checked_at = utcnow()
    record.last_error = None if success else message[:2000]
    log_integration(db, kind, action, success, message, duration_ms)


def log_integration(db: Session, kind: str, action: str, success: bool, message: str = "", duration_ms: int | None = None) -> None:
    db.add(IntegrationLog(created_at=utcnow(), integration_kind=kind, action=action, success=success, message=message[:4000], duration_ms=duration_ms))


class Timer:
    def __enter__(self):
        self.start = time.perf_counter()
        return self

    def __exit__(self, *exc):
        self.ms = int((time.perf_counter() - self.start) * 1000)
        return False
