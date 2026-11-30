"""Test configuration.

Tests run against a dedicated `<db>_test` database on the same Postgres server (real
Postgres + pgvector, no SQLite substitutes) and Redis database 15. The schema is created
with the real Alembic migrations.
"""
import os

from sqlalchemy.engine import make_url

_base_url = make_url(os.environ.get("DATABASE_URL", "postgresql+psycopg://nexus:nexus@localhost:5432/nexus"))
TEST_DB = f"{_base_url.database}_test"
os.environ["DATABASE_URL"] = _base_url.set(database=TEST_DB).render_as_string(hide_password=False)
os.environ["REDIS_URL"] = os.environ.get("REDIS_URL", "redis://localhost:6379/0").rsplit("/", 1)[0] + "/15"
os.environ["NEXUS_WEBHOOK_SECRET"] = "test-webhook-secret"
os.environ["NEXUS_AUTH_RATE_LIMIT_PER_MINUTE"] = "1000"
os.environ["NEXUS_UPLOAD_DIR"] = "/tmp/nexus-test-uploads"
os.environ["OPENAI_API_KEY"] = ""
os.environ["N8N_API_KEY"] = ""

import psycopg  # noqa: E402
import pytest  # noqa: E402
from alembic import command  # noqa: E402
from alembic.config import Config  # noqa: E402


def _create_test_database() -> None:
    admin_url = _base_url.set(drivername="postgresql", database="postgres").render_as_string(hide_password=False)
    with psycopg.connect(admin_url, autocommit=True) as conn:
        exists = conn.execute("SELECT 1 FROM pg_database WHERE datname = %s", (TEST_DB,)).fetchone()
        if exists:
            conn.execute(
                "SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE datname = %s AND pid <> pg_backend_pid()",
                (TEST_DB,),
            )
            conn.execute(f'DROP DATABASE "{TEST_DB}"')
        conn.execute(f'CREATE DATABASE "{TEST_DB}"')


@pytest.fixture(scope="session", autouse=True)
def database():
    _create_test_database()
    cfg = Config(os.path.join(os.path.dirname(__file__), "..", "alembic.ini"))
    cfg.set_main_option("script_location", os.path.join(os.path.dirname(__file__), "..", "alembic"))
    command.upgrade(cfg, "head")
    from app.services.bootstrap import run_bootstrap

    run_bootstrap()
    yield


TRUNCATE_EXCLUDE = {"alembic_version", "app_settings", "checkpoint_migrations"}


@pytest.fixture(autouse=True)
def clean_state(database):
    """Each test starts with empty business tables (seed data is re-applied)."""
    from sqlalchemy import text

    from app.core.redis import get_redis
    from app.db.session import engine
    from app.services.bootstrap import run_bootstrap

    with engine.begin() as conn:
        tables = [
            r[0]
            for r in conn.execute(text("SELECT tablename FROM pg_tables WHERE schemaname = 'public'"))
            if r[0] not in TRUNCATE_EXCLUDE
        ]
        if tables:
            conn.execute(text("TRUNCATE " + ", ".join(f'"{t}"' for t in tables) + " RESTART IDENTITY CASCADE"))
    get_redis().flushdb()
    run_bootstrap()
    yield


@pytest.fixture(autouse=True, scope="session")
def eager_celery():
    """Run Celery tasks synchronously so tests exercise the full asynchronous chain."""
    from app.workers.celery_app import celery_app

    celery_app.conf.task_always_eager = True
    celery_app.conf.task_eager_propagates = True
    yield


@pytest.fixture
def script():
    """Installs a scripted LLM for the duration of a test."""
    from app.services import llm
    from tests.fakes import Script, ScriptedChatModel

    s = Script()
    llm.set_chat_model_override(lambda model, temperature: ScriptedChatModel(script=s))
    yield s
    llm.set_chat_model_override(None)


@pytest.fixture
def fake_embeddings():
    from app.services import llm
    from tests.fakes import fake_embed

    llm.set_embedding_override(fake_embed)
    yield
    llm.set_embedding_override(None)


@pytest.fixture
def client():
    from fastapi.testclient import TestClient

    from app.main import app

    with TestClient(app) as c:
        yield c


ADMIN = {"email": "admin@example.com", "full_name": "Admin User", "password": "correct-horse-battery"}


@pytest.fixture
def admin_token(client):
    r = client.post("/api/v1/auth/setup", json=ADMIN)
    assert r.status_code == 200, r.text
    return r.json()["access_token"]


@pytest.fixture
def auth(admin_token):
    return {"Authorization": f"Bearer {admin_token}"}


def make_user(client, auth, role: str, email: str | None = None) -> dict:
    email = email or f"{role}@example.com"
    r = client.post("/api/v1/users", headers=auth, json={"email": email, "full_name": role.title(), "password": "password-1234", "role": role})
    assert r.status_code == 201, r.text
    r = client.post("/api/v1/auth/login", json={"email": email, "password": "password-1234"})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['access_token']}"}
