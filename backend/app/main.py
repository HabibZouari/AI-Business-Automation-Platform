"""FastAPI application factory."""
import logging
import time
import uuid

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from sqlalchemy import text

from app.api.router import api_router
from app.core.config import settings
from app.core.logging import configure_logging
from app.core.rate_limit import client_ip, hit
from app.core.redis import get_redis
from app.db.session import engine

configure_logging(settings.log_level)
log = logging.getLogger("nexus.api")

_problems = settings.insecure_settings()
if settings.is_production and _problems:
    raise RuntimeError("Refusing to start in production with insecure configuration: " + "; ".join(_problems))
for _p in _problems:
    log.warning("insecure configuration (acceptable only for development): %s", _p)

app = FastAPI(
    title="Nexus AI API",
    version="1.0.0",
    docs_url="/api/docs",
    redoc_url=None,
    openapi_url="/api/openapi.json",
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origins,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.middleware("http")
async def request_context(request: Request, call_next):
    request_id = request.headers.get("x-request-id") or uuid.uuid4().hex[:16]
    start = time.perf_counter()
    path = request.url.path
    # Global per-IP rate limit (health checks and websockets excluded).
    if path.startswith(settings.api_prefix) and not path.endswith("/health"):
        allowed, _ = hit(f"global:{client_ip(request)}", settings.rate_limit_per_minute)
        if not allowed:
            return JSONResponse({"detail": "Too many requests"}, status_code=429)
    response = await call_next(request)
    duration = int((time.perf_counter() - start) * 1000)
    response.headers["x-request-id"] = request_id
    response.headers["x-content-type-options"] = "nosniff"
    response.headers["x-frame-options"] = "DENY"
    response.headers["referrer-policy"] = "strict-origin-when-cross-origin"
    if not path.endswith("/health"):
        log.info(
            "%s %s %s",
            request.method,
            path,
            response.status_code,
            extra={"request_id": request_id, "path": path, "method": request.method, "status": response.status_code, "duration_ms": duration},
        )
    return response


@app.exception_handler(RequestValidationError)
async def validation_handler(request: Request, exc: RequestValidationError):
    errors = [{"loc": e.get("loc"), "msg": e.get("msg"), "type": e.get("type")} for e in exc.errors()]
    return JSONResponse({"detail": "Validation error", "errors": errors}, status_code=422)


@app.exception_handler(Exception)
async def unhandled_handler(request: Request, exc: Exception):
    log.exception("unhandled error on %s", request.url.path)
    return JSONResponse({"detail": "Internal server error"}, status_code=500)


@app.get(f"{settings.api_prefix}/health", tags=["system"])
def health():
    checks = {}
    try:
        with engine.connect() as conn:
            conn.execute(text("SELECT 1"))
        checks["database"] = "ok"
    except Exception as exc:
        checks["database"] = f"error: {exc.__class__.__name__}"
    try:
        get_redis().ping()
        checks["redis"] = "ok"
    except Exception as exc:
        checks["redis"] = f"error: {exc.__class__.__name__}"
    healthy = all(v == "ok" for v in checks.values())
    return JSONResponse({"status": "ok" if healthy else "degraded", "checks": checks}, status_code=200 if healthy else 503)


app.include_router(api_router, prefix=settings.api_prefix)
