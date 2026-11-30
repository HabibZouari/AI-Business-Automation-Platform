"""Configurable LLM provider layer.

Supports OpenAI and any OpenAI-compatible endpoint (Ollama, vLLM, LM Studio, gateways).
Everything that talks to a model goes through this module so the provider can be switched
in one place (Integrations > AI provider) without touching agent code.
"""
import logging
from dataclasses import dataclass
from typing import Optional, Sequence

from langchain_core.language_models import BaseChatModel
from openai import OpenAI
from sqlalchemy.orm import Session

from app.core.config import settings
from app.db.session import session_scope
from app.services.integrations import get_integration

log = logging.getLogger(__name__)


class LLMNotConfigured(RuntimeError):
    """Raised when no usable LLM provider is configured. Surfaced to users verbatim."""


@dataclass
class LLMConfig:
    provider: str
    api_key: str
    base_url: str
    default_model: str
    embedding_model: str
    enabled: bool
    embedding_base_url: str = ""

    @property
    def configured(self) -> bool:
        if not self.enabled:
            return False
        if self.provider == "openai":
            return bool(self.api_key)
        return bool(self.base_url)

    @property
    def structured_method(self) -> str:
        # OpenAI supports strict JSON-schema responses; compatible servers reliably support
        # tool/function calling, which LangChain uses to obtain structured output.
        return "json_schema" if self.provider == "openai" else "function_calling"


def load_llm_config(db: Optional[Session] = None) -> LLMConfig:
    def _load(session: Session) -> LLMConfig:
        eff = get_integration(session, "openai")
        c = eff.config
        return LLMConfig(
            provider=(c.get("provider") or "openai"),
            api_key=eff.secrets.get("api_key", ""),
            base_url=c.get("base_url") or "",
            default_model=c.get("default_model") or settings.llm_default_model,
            embedding_model=c.get("embedding_model") or settings.embedding_model,
            enabled=eff.enabled,
            embedding_base_url=c.get("embedding_base_url") or "",
        )

    if db is not None:
        return _load(db)
    with session_scope() as session:
        return _load(session)


# Test hook: tests replace this factory with a scripted fake chat model.
_chat_model_override = None


def set_chat_model_override(factory) -> None:
    global _chat_model_override
    _chat_model_override = factory


def get_chat_model(cfg: LLMConfig, model: Optional[str] = None, temperature: float = 0.2) -> BaseChatModel:
    if _chat_model_override is not None:
        return _chat_model_override(model or cfg.default_model, temperature)
    if not cfg.configured:
        raise LLMNotConfigured(
            "No AI provider is configured. Add an OpenAI API key (or an OpenAI-compatible base URL) in Integrations > AI provider."
        )
    from langchain_openai import ChatOpenAI

    kwargs = dict(
        model=model or cfg.default_model,
        temperature=temperature,
        timeout=settings.llm_timeout_seconds,
        max_retries=3,
        api_key=cfg.api_key or "not-required",
    )
    if cfg.base_url:
        kwargs["base_url"] = cfg.base_url
    return ChatOpenAI(**kwargs)


def structured(llm: BaseChatModel, schema, cfg: LLMConfig):
    """Structured output with the raw message kept (for token accounting)."""
    return llm.with_structured_output(schema, method=cfg.structured_method, include_raw=True)


# --- embeddings ------------------------------------------------------------------------

_embedding_override = None


def set_embedding_override(fn) -> None:
    global _embedding_override
    _embedding_override = fn


def _pad(vec: Sequence[float]) -> list[float]:
    dim = settings.embedding_store_dim
    if len(vec) > dim:
        raise ValueError(f"Embedding dimension {len(vec)} exceeds storage dimension {dim}; choose a model/dimensions <= {dim}.")
    return list(vec) + [0.0] * (dim - len(vec))


def embeddings_available(cfg: LLMConfig) -> bool:
    return _embedding_override is not None or (cfg.configured and bool(cfg.embedding_model))


def embed_texts(cfg: LLMConfig, texts: list[str]) -> list[list[float]]:
    """Embeds texts and zero-pads to the storage dimension (cosine similarity unaffected)."""
    if not texts:
        return []
    if _embedding_override is not None:
        return [_pad(v) for v in _embedding_override(texts)]
    if not cfg.configured:
        raise LLMNotConfigured("No AI provider configured for embeddings.")
    if cfg.embedding_base_url:
        # Separate (typically local, keyless) endpoint: never forward the chat provider's key.
        client = OpenAI(api_key="not-required", base_url=cfg.embedding_base_url, timeout=settings.llm_timeout_seconds, max_retries=3)
    else:
        client = OpenAI(api_key=cfg.api_key or "not-required", base_url=cfg.base_url or None, timeout=settings.llm_timeout_seconds, max_retries=3)
    kwargs = {}
    if cfg.provider == "openai" and not cfg.embedding_base_url and cfg.embedding_model.startswith("text-embedding-3"):
        kwargs["dimensions"] = settings.embedding_store_dim
    out: list[list[float]] = []
    for i in range(0, len(texts), 64):
        batch = [t[:8000] for t in texts[i : i + 64]]
        resp = client.embeddings.create(model=cfg.embedding_model, input=batch, **kwargs)
        out.extend(_pad(d.embedding) for d in sorted(resp.data, key=lambda d: d.index))
    return out


def test_connection(cfg: LLMConfig) -> str:
    """Performs a minimal real request. Returns a human-readable success message."""
    llm = get_chat_model(cfg, temperature=0)
    msg = llm.invoke("Reply with the single word: OK")
    detail = f"Chat model '{cfg.default_model}' responded ({str(msg.content)[:40]!r})."
    if cfg.embedding_model:
        try:
            vec = embed_texts(cfg, ["connection test"])
            detail += f" Embedding model '{cfg.embedding_model}' OK."
            del vec
        except Exception as exc:  # embeddings are optional: keyword search still works
            detail += f" Embedding model '{cfg.embedding_model}' failed: {exc.__class__.__name__}: {str(exc)[:200]}"
    return detail
