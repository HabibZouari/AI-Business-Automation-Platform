"""Failure handling: transient provider errors, retries from checkpoints, cancellation, config safety."""
import uuid

import httpx
import openai
import pytest
from sqlalchemy import select

from app.agents import runtime
from app.db.session import session_scope
from app.models import Agent, AgentRun, AgentStep, Task
from tests.fakes import answer, tool_call


def _connection_error() -> Exception:
    return openai.APIConnectionError(request=httpx.Request("POST", "http://llm/v1/chat/completions"))


def _queued_run(task: str) -> uuid.UUID:
    with session_scope() as db:
        agent = db.scalar(select(Agent).where(Agent.slug == "operations-agent"))
        run = runtime.start_run(db, agent, {"task": task}, enqueue=False)
        return run.id


def test_transient_error_requeues_then_resumes_from_checkpoint(client, script):
    run_id = _queued_run("Create a task to call the bank")
    # First LLM call succeeds (requests a tool), the second hits a provider outage.
    script.push(tool_call("create_task", {"title": "Call the bank"}), _connection_error())
    with pytest.raises(runtime.TransientRunError):
        runtime.execute_run(run_id)
    with session_scope() as db:
        run = db.get(AgentRun, run_id)
        assert run.status == "queued" and "Transient" in run.error
        assert db.scalar(select(Task)) is not None  # the tool already executed
    # Retry: continues from the checkpoint — the tool is NOT executed a second time.
    script.push(answer("Task created."))
    assert runtime.execute_run(run_id) == "completed"
    with session_scope() as db:
        assert len(db.scalars(select(Task)).all()) == 1
        steps = db.scalars(select(AgentStep).where(AgentStep.run_id == run_id)).all()
        assert any(s.name == "continue" for s in steps)
        assert db.get(AgentRun, run_id).attempts == 2


def test_gives_up_after_max_attempts(client, script):
    run_id = _queued_run("anything")
    for _ in range(runtime.MAX_ATTEMPTS):
        script.push(_connection_error())
    for attempt in range(runtime.MAX_ATTEMPTS - 1):
        with pytest.raises(runtime.TransientRunError):
            runtime.execute_run(run_id)
    assert runtime.execute_run(run_id) == "failed"
    with session_scope() as db:
        assert "APIConnectionError" in db.get(AgentRun, run_id).error


def test_cancelled_run_does_not_continue(client, auth, script):
    run_id = _queued_run("anything")
    r = client.post(f"/api/v1/runs/{run_id}/cancel", headers=auth)
    assert r.status_code == 204
    assert runtime.execute_run(run_id) == "cancelled"
    assert client.post(f"/api/v1/runs/{run_id}/cancel", headers=auth).status_code == 400


def test_failed_run_can_be_retried(client, auth):
    run_id = _queued_run("anything")
    assert runtime.execute_run(run_id) == "failed"  # no LLM configured
    r = client.post(f"/api/v1/runs/{run_id}/retry", headers=auth)
    assert r.status_code == 202 and r.json()["id"] != str(run_id)


def test_production_refuses_insecure_defaults():
    from app.core.config import Settings

    s = Settings(NEXUS_ENV="production", NEXUS_SECRET_KEY="change-me", NEXUS_WEBHOOK_SECRET="change-me", NEXUS_ENCRYPTION_KEY="")
    problems = s.insecure_settings()
    assert len(problems) == 4


def test_secrets_never_returned_by_integrations_api(client, auth):
    r = client.put("/api/v1/integrations/openai", headers=auth, json={"config": {"provider": "openai", "default_model": "gpt-4o-mini"}, "secrets": {"api_key": "sk-test-1234567890abcdef"}})
    assert r.status_code == 200
    body = r.text
    assert "sk-test" not in body and r.json()["secrets"]["has_api_key"] is True
    with session_scope() as db:
        from app.models import Integration

        stored = db.scalar(select(Integration).where(Integration.kind == "openai")).secrets_encrypted["api_key"]
    assert "sk-test" not in stored  # encrypted at rest
    listing = client.get("/api/v1/integrations", headers=auth).text
    assert "sk-test" not in listing


def test_log_redaction():
    from app.core.logging import redact

    line = redact('calling with api_key="sk-abcdefghijklmnop123" Authorization: Bearer eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiJ4In0.sig')
    assert "sk-abcdefghijklmnop123" not in line and "eyJhbGciOiJIUzI1NiJ9" not in line
