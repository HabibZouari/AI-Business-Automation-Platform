"""n8n integration tests. n8n's HTTP API is mocked with respx (tests only); the live
integration is exercised against a real n8n instance during deployment validation."""
import json
import uuid
from datetime import timedelta

import httpx
import respx
from sqlalchemy import select

from app.agents.schemas import EmailAnalysis
from app.core.config import settings
from app.core.security import sign_payload
from app.db.base import utcnow
from app.db.session import session_scope
from app.models import AgentRun, Approval, EmailMessage, Event, Notification, Schedule, Workflow, WorkflowExecution
from tests.fakes import answer, tool_call

HOOK_HEADERS = {"X-Nexus-Webhook-Secret": "test-webhook-secret"}
N8N = settings.n8n_base_url.rstrip("/")


def _workflow(key: str, path: str, risk: str = "low", active: bool = True) -> Workflow:
    with session_scope() as db:
        wf = Workflow(n8n_workflow_id=uuid.uuid4().hex[:16], key=key, name=key, active=active, webhook_path=path, webhook_method="POST", risk_level=risk, trigger_types=["webhook"])
        db.add(wf)
        db.flush()
        return wf


def test_hooks_reject_missing_or_wrong_secret(client):
    body = {"from": "a@b.io", "subject": "hi", "text": "hello"}
    assert client.post("/api/v1/hooks/n8n/emails", json=body).status_code == 401
    assert client.post("/api/v1/hooks/n8n/emails", json=body, headers={"X-Nexus-Webhook-Secret": "nope"}).status_code == 401


def test_hooks_accept_hmac_signature(client):
    raw = json.dumps({"title": "Signed", "message": "ok", "severity": "info"}).encode()
    headers = {"Content-Type": "application/json", **sign_payload(raw, "test-webhook-secret")}
    assert client.post("/api/v1/hooks/n8n/notifications", content=raw, headers=headers).status_code == 201
    bad = {**headers, "X-Nexus-Signature": "sha256=" + "0" * 64}
    assert client.post("/api/v1/hooks/n8n/notifications", content=raw, headers=bad).status_code == 401


@respx.mock
def test_inbound_email_runs_agent_and_resumes_n8n(client, script):
    resume = respx.post(url__regex=rf"{N8N}/webhook-waiting/42\?signature=abc").mock(return_value=httpx.Response(200, json={}))
    script.push(
        EmailAnalysis(category="support", priority="urgent", sentiment="negative", summary="Checkout is down.", requires_response=True, confidence=0.9),
        answer("Nothing else to do."),
    )
    body = {
        "from": "Ops Lead <lead@shop.io>".split("<")[1].rstrip(">"),
        "from_name": "Ops Lead",
        "subject": "Checkout down",
        "html": "<p>Our <b>checkout</b> fails since 9am</p>",
        "message_id": "<abc@shop.io>",
        "resume_url": "http://localhost:5678/webhook-waiting/42?signature=abc",
        "n8n_execution_id": "42",
    }
    r = client.post("/api/v1/hooks/n8n/emails", json=body, headers=HOOK_HEADERS)
    assert r.status_code == 202, r.text
    data = r.json()
    with session_scope() as db:
        email = db.get(EmailMessage, uuid.UUID(data["email_id"]))
        run = db.get(AgentRun, uuid.UUID(data["run_id"]))
    assert email.body == "Our checkout fails since 9am"  # HTML converted to text
    assert email.priority == "urgent" and email.status == "analyzed"
    assert run.status == "completed" and run.callback_sent_at is not None
    # Resume call hits the internal n8n host, keeps the signature and authenticates.
    assert resume.called
    req = resume.calls.last.request
    assert req.headers["authorization"].startswith("Basic ")
    assert json.loads(req.content)["analysis"]["priority"] == "urgent"
    # duplicate delivery is ignored
    again = client.post("/api/v1/hooks/n8n/emails", json=body, headers=HOOK_HEADERS).json()
    assert again["duplicate"] is True and again["email_id"] == data["email_id"]


def test_callback_ssrf_guard():
    from app.agents.runtime import _internal_callback_url

    assert _internal_callback_url("http://evil.example.com/webhook-waiting/1?signature=x") == f"{N8N}/webhook-waiting/1?signature=x"
    assert _internal_callback_url("http://n8n:5678/rest/owner/setup") is None
    assert _internal_callback_url("http://169.254.169.254/latest/meta-data") is None


def test_execution_error_event_creates_failure_records(client):
    wf = _workflow("some-flow", "x")
    r = client.post(
        "/api/v1/hooks/n8n/execution-events",
        headers=HOOK_HEADERS,
        json={"status": "error", "n8n_execution_id": "991", "n8n_workflow_id": wf.n8n_workflow_id, "error_message": "SMTP refused", "last_node": "Send Email"},
    )
    assert r.status_code == 200
    with session_scope() as db:
        ex = db.scalar(select(WorkflowExecution).where(WorkflowExecution.n8n_execution_id == "991"))
        assert ex.status == "error" and ex.error_node == "Send Email" and ex.workflow_id == wf.id
        assert db.scalar(select(Event).where(Event.type == "workflow_execution.failed")) is not None
        assert db.scalar(select(Notification).where(Notification.title.like("Workflow failed%"))) is not None


@respx.mock
def test_trigger_records_n8n_execution_id(client, auth):
    wf = _workflow("report-flow", "nexus/business-report")
    route = respx.post(f"{N8N}/webhook/nexus/business-report").mock(return_value=httpx.Response(202, json={"accepted": True, "executionId": "77"}))
    r = client.post(f"/api/v1/workflows/{wf.id}/trigger", headers=auth, json={"payload": {"period_days": 7}})
    assert r.status_code == 202, r.text
    execution = r.json()["execution"]
    assert execution["n8n_execution_id"] == "77" and execution["status"] == "running"
    sent = json.loads(route.calls.last.request.content)
    assert sent["period_days"] == 7 and "correlation_id" in sent["_nexus"]
    assert route.calls.last.request.headers["x-nexus-webhook-secret"] == settings.webhook_secret


@respx.mock
def test_trigger_inactive_or_missing_webhook_fails_cleanly(client, auth):
    wf = _workflow("gone", "nexus/gone")
    respx.post(f"{N8N}/webhook/nexus/gone").mock(return_value=httpx.Response(404, json={"message": "not registered"}))
    r = client.post(f"/api/v1/workflows/{wf.id}/trigger", headers=auth, json={"payload": {}})
    assert r.status_code == 502 and "not registered" in r.json()["detail"]
    with session_scope() as db:
        ex = db.scalar(select(WorkflowExecution).where(WorkflowExecution.workflow_id == wf.id))
    assert ex.status == "error"


def test_high_risk_workflow_trigger_requires_approval(client, auth):
    wf = _workflow("payroll", "nexus/payroll", risk="high")
    r = client.post(f"/api/v1/workflows/{wf.id}/trigger", headers=auth, json={"payload": {"month": 11}, "reason": "monthly run"})
    assert r.status_code == 202 and r.json()["approval_required"] is True
    with session_scope() as db:
        approval = db.get(Approval, uuid.UUID(r.json()["approval_id"]))
    assert approval.action_type == "trigger_workflow" and approval.payload["payload"] == {"month": 11}


@respx.mock
def test_internal_email_is_sent_without_approval(client, auth, script):
    _workflow("nexus-send-email", "nexus/send-email", risk="medium")
    send = respx.post(f"{N8N}/webhook/nexus/send-email").mock(return_value=httpx.Response(202, json={"executionId": "5"}))
    r = client.post("/api/v1/agents", headers=auth, json={"slug": "mailer", "name": "Mailer", "template": "custom", "tools": ["send_email"]})
    agent_id = r.json()["id"]
    script.push(tool_call("send_email", {"to": "team@example.com", "subject": "Hi", "body": "Internal update"}), answer("sent"))
    run_id = client.post(f"/api/v1/agents/{agent_id}/run", headers=auth, json={"task": "email the team"}).json()["id"]
    with session_scope() as db:
        run = db.get(AgentRun, uuid.UUID(run_id))
        assert db.scalar(select(Approval)) is None  # example.com is an internal domain
    assert run.status == "completed" and send.called
    assert run.output["verified_actions"][0]["status"] == "ok"


def test_schedule_tick_starts_agent_run(client, auth):
    from app.services.schedules import tick

    with session_scope() as db:
        from app.models import Agent

        agent = db.scalar(select(Agent).where(Agent.slug == "operations-agent"))
        db.add(Schedule(name="Daily ops check", cron="0 9 * * *", timezone="UTC", target_type="agent", target_id=agent.id, payload={"task": "check tasks"}, enabled=True, next_run_at=utcnow() - timedelta(minutes=1)))
    assert tick() == 1
    with session_scope() as db:
        sched = db.scalar(select(Schedule))
        run = db.scalar(select(AgentRun).where(AgentRun.trigger == "schedule"))
    assert sched.next_run_at > utcnow() and sched.last_run_at is not None
    assert run is not None  # fails afterwards for lack of an LLM, which is expected here


def test_sync_makes_new_workflows_visible_in_same_transaction(client):
    """Regression: install_pack assigns keys right after syncing on a fresh install."""
    from app.services.workflows import sync_workflows

    class FakeClient:
        def list_workflows(self):
            return [{"id": "wf1", "name": "Intake", "active": True, "nodes": [{"type": "n8n-nodes-base.webhook", "parameters": {"path": "nexus/email-inbound", "httpMethod": "POST"}}], "connections": {}}]

    with session_scope() as db:
        assert sync_workflows(db, FakeClient()) == 1
        row = db.scalar(select(Workflow).where(Workflow.n8n_workflow_id == "wf1"))
        assert row is not None and row.webhook_path == "nexus/email-inbound" and row.trigger_types == ["webhook"]


def test_schedule_validation(client, auth):
    r = client.post("/api/v1/schedules", headers=auth, json={"name": "bad", "cron": "61 * * * *", "target_type": "report"})
    assert r.status_code == 422
    r = client.post("/api/v1/schedules", headers=auth, json={"name": "Weekly report", "cron": "0 7 * * 1", "timezone": "Europe/Paris", "target_type": "report", "payload": {"period_days": 7}})
    assert r.status_code == 201 and r.json()["next_run_at"]


def test_lenient_decoding_of_model_output():
    from app.agents.tools.builtin import QueryMetricsArgs

    a = EmailAnalysis.model_validate({"category": "complaint", "priority": "high", "summary": "x", "requires_response": True, "entities": '[{"type": "order_number", "value": "1"}],', "confidence": None})
    assert a.entities[0].value == "1" and a.confidence is None
    b = EmailAnalysis.model_validate({"category": "other", "priority": "low", "summary": "x", "requires_response": False, "entities": "garbage"})
    assert b.entities == []
    q = QueryMetricsArgs.model_validate({"metrics": '["agent_runs", "tokens_used"]'})
    assert q.metrics == ["agent_runs", "tokens_used"]
