"""Structured JSON logging with secret redaction."""
import json
import logging
import re
import sys
from datetime import datetime, timezone

_REDACT_PATTERNS = [
    re.compile(r"sk-[A-Za-z0-9_\-]{10,}"),  # OpenAI style keys
    re.compile(r"(?i)(authorization|x-n8n-api-key|x-nexus-webhook-secret|api[_-]?key|password|secret|token)(\"?\s*[:=]\s*\"?)([^\s\",}]+)"),
    re.compile(r"eyJ[A-Za-z0-9_\-]+\.[A-Za-z0-9_\-]+\.[A-Za-z0-9_\-]+"),  # JWTs
]


def redact(text: str) -> str:
    text = _REDACT_PATTERNS[0].sub("sk-***", text)
    text = _REDACT_PATTERNS[1].sub(lambda m: f"{m.group(1)}{m.group(2)}***", text)
    text = _REDACT_PATTERNS[2].sub("***jwt***", text)
    return text


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        payload = {
            "ts": datetime.now(timezone.utc).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "msg": redact(record.getMessage()),
        }
        for key in ("request_id", "path", "method", "status", "duration_ms", "run_id", "task"):
            if hasattr(record, key):
                payload[key] = getattr(record, key)
        if record.exc_info:
            payload["exc"] = redact(self.formatException(record.exc_info))
        return json.dumps(payload, default=str)


def configure_logging(level: str = "INFO") -> None:
    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(JsonFormatter())
    root = logging.getLogger()
    root.handlers = [handler]
    root.setLevel(level.upper())
    # third-party noise
    for noisy in ("httpx", "httpcore", "openai", "urllib3"):
        logging.getLogger(noisy).setLevel(logging.WARNING)
