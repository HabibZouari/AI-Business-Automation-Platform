"""BI, reports, dashboard, tasks, settings, notifications, audit and realtime."""
import json
from datetime import date, timedelta

from app.agents.schemas import ReportNarrative
from tests.conftest import make_user
from tests.fakes import answer

TODAY = date.today()
CSV = "\n".join(["date,region,revenue,orders"] + [f"{(TODAY - timedelta(days=i)).isoformat()},{'EU' if i % 2 else 'US'},{100 + i * 10},{i + 1}" for i in range(10)]).encode()


def test_dataset_upload_and_kpis(client, auth):
    r = client.post("/api/v1/datasets", headers=auth, files={"file": ("sales.csv", CSV, "text/csv")}, data={"name": "Sales", "description": "Daily sales"})
    assert r.status_code == 201, r.text
    ds = r.json()
    assert ds["row_count"] == 10 and ds["date_column"] == "date"
    assert {c["name"]: c["type"] for c in ds["columns"]} == {"date": "date", "region": "text", "revenue": "number", "orders": "number"}
    r = client.post("/api/v1/kpis", headers=auth, json={"name": "Revenue", "source": "dataset", "dataset_id": ds["id"], "column": "revenue", "aggregation": "sum", "unit": "EUR", "target": 1000})
    assert r.status_code == 201, r.text
    kpi = r.json()
    assert kpi["value"] == sum(100 + i * 10 for i in range(10)) and kpi["on_target"] is True
    assert len(kpi["series"]) == 10
    r = client.post("/api/v1/kpis", headers=auth, json={"name": "Bad", "source": "dataset", "dataset_id": ds["id"], "column": "region", "aggregation": "sum"})
    assert r.status_code == 422  # text column cannot be summed
    r = client.post("/api/v1/kpis", headers=auth, json={"name": "Agent success", "source": "metric", "metric": "agent_success_rate", "target": 90})
    assert r.status_code == 201 and r.json()["value"] is None  # no runs yet -> no invented number


def test_overview_timeseries_and_anomalies(client, auth):
    r = client.get("/api/v1/analytics/overview", headers=auth, params={"start": (TODAY - timedelta(days=7)).isoformat(), "end": TODAY.isoformat()})
    assert r.status_code == 200 and "time_saved_minutes" in r.json()["metrics"]
    r = client.get("/api/v1/analytics/timeseries", headers=auth, params=[("metric", "agent_runs"), ("metric", "emails_received")])
    assert set(r.json()["series"]) == {"agent_runs", "emails_received"}
    assert client.get("/api/v1/analytics/timeseries", headers=auth, params={"metric": "nope"}).status_code == 422
    assert client.get("/api/v1/analytics/anomalies", headers=auth).json() == []


def test_report_generation_and_export(client, auth, script):
    script.push(answer("Volumes are low; little data."), ReportNarrative(executive_summary="Quiet week with no automation activity.", highlights=["agent_runs: 0"], recommendations=["Connect email intake"], data_limitations=["No data in period"]))
    r = client.post("/api/v1/reports/generate", headers=auth, json={"start": (TODAY - timedelta(days=7)).isoformat(), "end": TODAY.isoformat()})
    assert r.status_code == 202, r.text
    report_id = r.json()["id"]
    report = client.get(f"/api/v1/reports/{report_id}", headers=auth).json()
    assert report["status"] == "completed" and report["narrative"].startswith("Quiet week")
    assert report["recommendations"] == ["Connect email intake"]
    md = client.get(f"/api/v1/reports/{report_id}/export", headers=auth, params={"format": "md"})
    assert md.status_code == 200 and "## Metrics" in md.text and "attachment" in md.headers["content-disposition"]
    csv_ = client.get(f"/api/v1/reports/{report_id}/export", headers=auth, params={"format": "csv"})
    assert csv_.text.startswith("metric,key,value")


def test_dashboard_reflects_real_data(client, auth):
    before = client.get("/api/v1/dashboard/summary", headers=auth).json()["counters"]
    assert before["agents_total"] >= 5 and before["pending_approvals"] == 0
    client.post("/api/v1/tasks", headers=auth, json={"title": "Call the bank", "priority": "high"})
    after = client.get("/api/v1/dashboard/summary", headers=auth).json()
    assert after["counters"]["tasks_created"] == before["tasks_created"] + 1
    assert after["time_saved"]["estimate"] is True
    activity = client.get("/api/v1/dashboard/activity", headers=auth).json()
    assert activity[0]["type"] == "task.created"


def test_tasks_crud(client, auth):
    t = client.post("/api/v1/tasks", headers=auth, json={"title": "Renew insurance", "priority": "urgent"}).json()
    r = client.patch(f"/api/v1/tasks/{t['id']}", headers=auth, json={"status": "done"})
    assert r.json()["status"] == "done" and r.json()["completed_at"]
    assert client.get("/api/v1/tasks", headers=auth).json()["counts"] == {"done": 1}
    assert client.delete(f"/api/v1/tasks/{t['id']}", headers=auth).status_code == 204


def test_settings_validation_and_rbac(client, auth):
    assert client.put("/api/v1/settings/internal_email_domains", headers=auth, json={"domains": ["acme.com", "@corp.io"]}).json() == {"domains": ["acme.com", "corp.io"]}
    assert client.put("/api/v1/settings/internal_email_domains", headers=auth, json={"domains": ["not a domain"]}).status_code == 422
    manager = make_user(client, auth, "manager")
    assert client.put("/api/v1/settings/anomaly_detection", headers=manager, json={"z_threshold": 3}).status_code == 403
    assert client.get("/api/v1/audit-logs", headers=manager).status_code == 403
    logs = client.get("/api/v1/audit-logs", headers=auth).json()
    assert any(i["action"] == "settings.update" for i in logs["items"])


def test_notifications_read(client, auth):
    client.post("/api/v1/hooks/n8n/notifications", headers={"X-Nexus-Webhook-Secret": "test-webhook-secret"}, json={"title": "Hello", "message": "x", "severity": "info"})
    n = client.get("/api/v1/notifications", headers=auth).json()
    assert n["unread"] == 1
    client.post("/api/v1/notifications/read", headers=auth, json={})
    assert client.get("/api/v1/notifications", headers=auth).json()["unread"] == 0


def test_websocket_requires_token_and_streams(client, auth, admin_token):
    from starlette.websockets import WebSocketDisconnect

    from app.services import realtime

    try:
        with client.websocket_connect("/api/v1/ws?token=bad") as ws:
            ws.receive_text()
        raise AssertionError("expected rejection")
    except WebSocketDisconnect as exc:
        assert exc.code == 4401
    with client.websocket_connect(f"/api/v1/ws?token={admin_token}") as ws:
        ws.send_text("ping")
        assert json.loads(ws.receive_text())["kind"] == "pong"
        realtime.publish("run", {"id": "abc", "status": "completed"})
        msg = json.loads(ws.receive_text())
        assert msg == {"kind": "run", "data": {"id": "abc", "status": "completed"}}
