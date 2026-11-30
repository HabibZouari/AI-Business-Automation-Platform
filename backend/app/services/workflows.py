"""Workflow management on top of n8n: sync, trigger, monitor, install/import/export.

Responsibilities split:
  * n8n executes workflows (its own engine, editor and credentials).
  * Nexus keeps a synced catalogue (`workflows`) with Nexus-only metadata (key, risk level),
    records every execution it can see (`workflow_executions`), triggers workflows through
    authenticated webhooks and receives execution events back.
"""
import copy
import json
import logging
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any, Optional

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import settings
from app.db.base import utcnow
from app.db.hooks import on_commit
from app.db.session import session_scope
from app.models import EventSubscription, Workflow, WorkflowExecution
from app.services import realtime
from app.services.app_settings import get_setting, set_setting
from app.services.events import emit_event
from app.services.integrations import Timer, get_integration, log_integration, record_check
from app.services.n8n import N8nClient, N8nError, N8nNotConfigured
from app.services.notifications import notify

log = logging.getLogger(__name__)

PACK_DIR = Path(__file__).resolve().parent.parent.parent / "n8n_pack"
PACK_KEYS = {
    "send_email": "nexus-send-email",
    "email_intake": "nexus-email-intake",
    "document_routing": "nexus-document-routing",
    "business_report": "nexus-business-report",
    "event_alert": "nexus-event-alert",
    "error_handler": "nexus-error-handler",
}
FINAL_STATUSES = {"success", "error", "crashed", "canceled"}
STATUS_MAP = {"new": "pending", "unknown": "running"}


class WorkflowError(RuntimeError):
    pass


def _parse_ts(value: Optional[str]) -> Optional[datetime]:
    if not value:
        return None
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None


def _describe(defn: dict) -> dict:
    nodes = defn.get("nodes", [])
    triggers = []
    webhook_path = webhook_method = None
    for n in nodes:
        t = n.get("type", "")
        if t.endswith(".webhook"):
            triggers.append("webhook")
            if webhook_path is None:
                webhook_path = n.get("parameters", {}).get("path")
                webhook_method = n.get("parameters", {}).get("httpMethod", "GET")
        elif t.endswith("scheduleTrigger") or t.endswith(".cron"):
            triggers.append("schedule")
        elif t.endswith("errorTrigger"):
            triggers.append("error")
        elif t.endswith("emailReadImap"):
            triggers.append("imap")
        elif "trigger" in t.lower():
            triggers.append(t.split(".")[-1])
    return {"trigger_types": sorted(set(triggers)), "webhook_path": webhook_path, "webhook_method": webhook_method, "node_count": len(nodes)}


def _strip_definition(defn: dict) -> dict:
    """Definition snapshot stored in Nexus (no pinned data, credentials as references only)."""
    keep = {k: defn.get(k) for k in ("name", "nodes", "connections", "settings")}
    return json.loads(json.dumps(keep, default=str))


# --- sync -----------------------------------------------------------------------------------


def sync_workflows(db: Session, client: N8nClient) -> int:
    remote = client.list_workflows()
    seen = set()
    for wf in remote:
        seen.add(wf["id"])
        row = db.scalar(select(Workflow).where(Workflow.n8n_workflow_id == wf["id"]))
        meta = _describe(wf)
        if row is None:
            row = Workflow(n8n_workflow_id=wf["id"], name=wf["name"])
            db.add(row)
        row.name = wf["name"]
        row.active = bool(wf.get("active"))
        row.tags = [t["name"] for t in wf.get("tags", []) if isinstance(t, dict)]
        row.trigger_types = meta["trigger_types"]
        row.webhook_path = meta["webhook_path"]
        row.webhook_method = meta["webhook_method"]
        row.node_count = meta["node_count"]
        row.definition = _strip_definition(wf)
        row.n8n_updated_at = _parse_ts(wf.get("updatedAt"))
        row.synced_at = utcnow()
        row.archived = bool(wf.get("isArchived"))
    db.flush()  # make new rows visible to follow-up queries in this transaction
    for row in db.scalars(select(Workflow).where(Workflow.archived.is_(False))):
        if row.n8n_workflow_id not in seen:
            row.archived = True
            row.active = False
    db.flush()
    return len(remote)


def _apply_execution(row: WorkflowExecution, data: dict) -> bool:
    status = STATUS_MAP.get(data.get("status") or "", data.get("status") or "running")
    if not data.get("status"):
        status = "success" if data.get("finished") else "running"
    changed = row.status != status
    row.status = status
    row.mode = data.get("mode") or row.mode
    row.started_at = _parse_ts(data.get("startedAt")) or row.started_at
    row.finished_at = _parse_ts(data.get("stoppedAt")) if status in FINAL_STATUSES else None
    return changed


def _workflow_ids(db: Session) -> dict[str, uuid.UUID]:
    return {w.n8n_workflow_id: w.id for w in db.scalars(select(Workflow))}


def sync_executions(db: Session, client: N8nClient, limit: int = 100) -> int:
    wf_ids = _workflow_ids(db)
    new_failures = []
    for data in client.list_executions(limit=limit):
        exec_id = str(data["id"])
        row = db.scalar(select(WorkflowExecution).where(WorkflowExecution.n8n_execution_id == exec_id))
        if row is None:
            row = WorkflowExecution(n8n_execution_id=exec_id, source="n8n", input={})
            db.add(row)
        before = row.status
        row.n8n_workflow_id = str(data.get("workflowId"))
        row.workflow_id = wf_ids.get(row.n8n_workflow_id)
        _apply_execution(row, data)
        if row.status in ("error", "crashed") and before not in ("error", "crashed"):
            new_failures.append(row)
    db.flush()
    for row in new_failures:
        if not row.error:
            _fetch_error(client, row)
        _on_failure(db, row)
    return len(new_failures)


def _fetch_error(client: N8nClient, row: WorkflowExecution) -> None:
    try:
        detail = client.get_execution(row.n8n_execution_id, include_data=True)
        result = (detail.get("data") or {}).get("resultData") or {}
        err = result.get("error") or {}
        row.error = (err.get("message") or err.get("description") or "Execution failed")[:4000]
        row.error_node = result.get("lastNodeExecuted")
    except N8nError as exc:
        row.error = row.error or f"Execution failed (details unavailable: {exc})"


def _on_failure(db: Session, row: WorkflowExecution) -> None:
    name = row.workflow.name if row.workflow else f"workflow {row.n8n_workflow_id}"
    emit_event(db, "workflow_execution.failed", {"execution_id": str(row.id), "n8n_execution_id": row.n8n_execution_id, "workflow": name, "error": row.error, "node": row.error_node})
    notify(db, f"Workflow failed: {name}", row.error or "", severity="critical", link=f"/workflows/executions/{row.id}", source="n8n")


def poll_running() -> int:
    """Refreshes non-final executions that Nexus knows about (fast status updates)."""
    with session_scope() as db:
        try:
            client = N8nClient.from_db(db)
        except N8nNotConfigured:
            return 0
        rows = db.scalars(
            select(WorkflowExecution).where(WorkflowExecution.status.in_(["pending", "running", "waiting"]), WorkflowExecution.n8n_execution_id.is_not(None)).limit(50)
        ).all()
        updated = 0
        for row in rows:
            try:
                data = client.get_execution(row.n8n_execution_id)
            except N8nError as exc:
                if exc.status == 404:
                    row.status = "canceled"
                    row.error = "Execution no longer exists in n8n"
                continue
            if _apply_execution(row, data):
                updated += 1
                if row.status in ("error", "crashed"):
                    _fetch_error(client, row)
                    _on_failure(db, row)
                realtime.publish("execution", {"id": str(row.id), "status": row.status})
        return updated


def sync_all() -> dict:
    with session_scope() as db:
        try:
            client = N8nClient.from_db(db)
        except N8nNotConfigured as exc:
            return {"skipped": str(exc)}
        with Timer() as t:
            try:
                workflows = sync_workflows(db, client)
                failures = sync_executions(db, client)
                ok, msg = True, f"synced {workflows} workflows"
            except N8nError as exc:
                ok, msg, workflows, failures = False, str(exc), 0, 0
        record = get_integration(db, "n8n").record
        if record is None or record.status != ("connected" if ok else "error") or not ok:
            record_check(db, "n8n", ok, msg, t.ms, action="sync")
        else:
            record.last_checked_at = utcnow()
    realtime.publish("workflows", {"synced": workflows})
    return {"workflows": workflows, "new_failures": failures, "ok": ok}


# --- triggering -----------------------------------------------------------------------------


def trigger_workflow(
    db: Session,
    workflow: Workflow,
    payload: dict,
    *,
    source: str = "nexus",
    agent_run_id: Optional[uuid.UUID] = None,
    user_id: Optional[uuid.UUID] = None,
    retry_of_id: Optional[uuid.UUID] = None,
    skip_policy: bool = True,
) -> WorkflowExecution:
    """Triggers a workflow through its webhook and records the execution.

    Policy (approval) checks are done by callers that represent a decision point (agent tools,
    the API trigger endpoint); system-configured triggers (events, schedules) run directly.
    """
    if workflow.archived:
        raise WorkflowError(f"Workflow '{workflow.name}' was deleted in n8n")
    if not workflow.webhook_path:
        raise WorkflowError(f"Workflow '{workflow.name}' has no webhook trigger; it can only run from n8n")
    if not workflow.active:
        raise WorkflowError(f"Workflow '{workflow.name}' is not active in n8n")
    try:
        client = N8nClient.from_db(db, require_key=False)
    except N8nNotConfigured as exc:
        raise WorkflowError(str(exc))
    correlation = uuid.uuid4().hex
    execution = WorkflowExecution(
        workflow_id=workflow.id,
        n8n_workflow_id=workflow.n8n_workflow_id,
        status="pending",
        source=source,
        correlation_id=correlation,
        input=payload,
        started_at=utcnow(),
        agent_run_id=agent_run_id,
        triggered_by=user_id,
        retry_of_id=retry_of_id,
    )
    db.add(execution)
    db.flush()
    body = {**payload, "_nexus": {"correlation_id": correlation, "source": source, "execution_id": str(execution.id)}}
    failure: Optional[N8nError] = None
    with Timer() as t:
        try:
            status_code, response = client.call_webhook(workflow.webhook_path, body, method=workflow.webhook_method or "POST")
        except N8nError as exc:
            failure = exc
    if failure is not None:
        execution.status = "error"
        execution.error = str(failure)
        execution.finished_at = utcnow()
        log_integration(db, "n8n", f"trigger:{workflow.name}", False, str(failure), t.ms)
        db.flush()
        raise WorkflowError(str(failure)) from failure
    exec_id = response.get("executionId") if isinstance(response, dict) else None
    if exec_id is not None:
        exec_id = str(exec_id)
        dup = db.scalar(select(WorkflowExecution).where(WorkflowExecution.n8n_execution_id == exec_id, WorkflowExecution.id != execution.id))
        if dup is not None:  # already picked up by a concurrent sync: merge into ours
            db.delete(dup)
            db.flush()
        execution.n8n_execution_id = exec_id
    execution.status = "running"
    execution.result = {"webhook_response": response} if not isinstance(response, str) else {"webhook_response": response[:500]}
    log_integration(db, "n8n", f"trigger:{workflow.name}", True, f"HTTP {status_code}, execution {exec_id}", t.ms)
    exec_row_id = execution.id
    on_commit(db, lambda: realtime.publish("execution", {"id": str(exec_row_id), "status": "running"}))
    return execution


def find_pack_workflow(db: Session, pack_key: str) -> Optional[Workflow]:
    key = PACK_KEYS.get(pack_key, pack_key)
    return db.scalar(select(Workflow).where(Workflow.key == key, Workflow.archived.is_(False)))


def trigger_pack_workflow(db: Session, pack_key: str, payload: dict, **kwargs) -> WorkflowExecution:
    wf = find_pack_workflow(db, pack_key)
    if wf is None:
        raise WorkflowError(f"The Nexus workflow '{PACK_KEYS.get(pack_key, pack_key)}' is not installed. Install the workflow pack in Workflows.")
    return trigger_workflow(db, wf, payload, **kwargs)


def record_execution_event(db: Session, data: dict) -> WorkflowExecution:
    """Execution callbacks from n8n (success notifications and the error workflow)."""
    exec_id = str(data.get("n8n_execution_id") or "")
    if not exec_id:
        raise WorkflowError("n8n_execution_id is required")
    row = db.scalar(select(WorkflowExecution).where(WorkflowExecution.n8n_execution_id == exec_id))
    if row is None:
        row = WorkflowExecution(n8n_execution_id=exec_id, source="n8n", input={}, started_at=utcnow())
        db.add(row)
    wf_id = str(data.get("n8n_workflow_id") or "") or row.n8n_workflow_id
    if wf_id:
        row.n8n_workflow_id = wf_id
        wf = db.scalar(select(Workflow).where(Workflow.n8n_workflow_id == wf_id))
        row.workflow_id = wf.id if wf else row.workflow_id
    status = data.get("status", "success")
    previous = row.status
    row.status = "error" if status in ("error", "failed") else "success"
    row.finished_at = utcnow()
    if row.status == "error":
        row.error = (data.get("error_message") or "Workflow failed")[:4000]
        row.error_node = data.get("last_node")
    if data.get("result") is not None:
        row.result = {**(row.result or {}), "callback": data["result"]}
    db.flush()
    if row.status == "error" and previous not in ("error", "crashed"):
        _on_failure(db, row)
    exec_row_id, status_now = row.id, row.status
    on_commit(db, lambda: realtime.publish("execution", {"id": str(exec_row_id), "status": status_now}))
    return row


# --- pack installation, import & export -------------------------------------------------------


def _pack_templates() -> list[dict]:
    templates = []
    for path in sorted(PACK_DIR.glob("*.json")):
        templates.append(json.loads(path.read_text(encoding="utf-8")))
    return templates


def _ensure_credentials(db: Session, client: N8nClient, state: dict) -> dict[str, dict]:
    """Creates (once) the n8n credentials used by the pack. Returns {placeholder: {id, name}}."""
    creds = state.setdefault("credentials", {})
    smtp = get_integration(db, "smtp")
    specs = {
        "webhook_auth": ("Nexus Webhook Auth", "httpHeaderAuth", {"name": "X-Nexus-Webhook-Secret", "value": settings.webhook_secret}),
        "resume_auth": ("Nexus Resume Auth", "httpBasicAuth", {"user": "nexus", "password": settings.webhook_secret}),
        "smtp": (
            "Nexus SMTP",
            "smtp",
            {
                "user": smtp.config.get("username") or "",
                "password": smtp.secrets.get("password", ""),
                "host": smtp.config.get("host") or "mailpit",
                "port": int(smtp.config.get("port") or 1025),
                "secure": False,
                "disableStartTls": not bool(smtp.config.get("use_tls")),
            },
        ),
    }
    try:
        existing = {(c["name"], c["type"]): c["id"] for c in client.list_credentials()}
    except N8nError:
        existing = {}
    for key, (name, type_, data) in specs.items():
        cred_id = (creds.get(key) or {}).get("id") or existing.get((name, type_))
        if cred_id:
            # Keep secrets in sync (e.g. after rotating NEXUS_WEBHOOK_SECRET).
            try:
                client.update_credential(cred_id, name, type_, data)
            except N8nError as exc:
                log.warning("could not update n8n credential %s: %s", name, exc)
            creds[key] = {"id": cred_id, "name": name}
            continue
        created = client.create_credential(name, type_, data)
        creds[key] = {"id": created["id"], "name": created["name"]}
    return creds


def _render(template: dict, values: dict[str, str]) -> dict:
    text = json.dumps({k: v for k, v in template.items() if k != "nexus"})
    for placeholder, value in values.items():
        text = text.replace(placeholder, value)
    return json.loads(text)


def install_pack(db: Session, activate: bool = True) -> dict:
    """Installs or updates the Nexus workflow pack in n8n, then syncs it back."""
    client = N8nClient.from_db(db)
    state = copy.deepcopy(get_setting(db, "n8n_pack") or {})
    try:
        creds = _ensure_credentials(db, client, state)
    finally:
        set_setting(db, "n8n_pack", state)
    notify_to = ",".join((get_setting(db, "notification_recipients") or {}).get("emails", [])) or "ops@example.com"
    smtp_from = get_integration(db, "smtp").config.get("from_address") or "nexus@example.com"
    values = {
        "__NEXUS_API_URL__": settings.internal_api_url.rstrip("/"),
        "__APP_URL__": settings.public_app_url.rstrip("/"),
        "__CRED_WEBHOOK_AUTH_ID__": creds["webhook_auth"]["id"],
        "__CRED_RESUME_AUTH_ID__": creds["resume_auth"]["id"],
        "__CRED_SMTP_ID__": creds["smtp"]["id"],
        "__NOTIFY_EMAIL__": notify_to,
        "__SMTP_FROM__": smtp_from,
    }
    installed = state.setdefault("workflows", {})
    templates = sorted(_pack_templates(), key=lambda t: 0 if t["nexus"]["key"] == "nexus-error-handler" else 1)
    tag_id = client.ensure_tag("nexus")
    remote = client.list_workflows()
    existing_ids = {w["id"] for w in remote}
    by_name = {w["name"]: w["id"] for w in remote if not w.get("isArchived")}
    report = []
    for tpl in templates:
        meta = tpl["nexus"]
        values["__ERROR_WORKFLOW_ID__"] = installed.get("nexus-error-handler", "")
        definition = _render(tpl, values)
        if meta["key"] == "nexus-error-handler":
            definition.get("settings", {}).pop("errorWorkflow", None)
        wf_id = installed.get(meta["key"])
        if not (wf_id and wf_id in existing_ids):
            wf_id = by_name.get(definition["name"])  # adopt a previously installed copy
            if wf_id:
                installed[meta["key"]] = wf_id
        if wf_id and wf_id in existing_ids:
            if meta.get("activate", True):
                try:
                    client.deactivate(wf_id)
                except N8nError:
                    pass
            client.update_workflow(wf_id, definition)
            action = "updated"
        else:
            wf_id = client.create_workflow(definition)["id"]
            installed[meta["key"]] = wf_id
            action = "created"
        try:
            client.set_workflow_tags(wf_id, [tag_id])
        except N8nError as exc:
            log.warning("could not tag workflow %s: %s", wf_id, exc)
        activated = False
        if activate and meta.get("activate", True):
            client.activate(wf_id)
            activated = True
        report.append({"key": meta["key"], "n8n_id": wf_id, "action": action, "active": activated})
    set_setting(db, "n8n_pack", state)
    sync_workflows(db, client)
    for tpl in templates:
        meta = tpl["nexus"]
        row = db.scalar(select(Workflow).where(Workflow.n8n_workflow_id == installed[meta["key"]]))
        if row:
            row.key = meta["key"]
            row.description = meta.get("description", "")
            row.risk_level = meta.get("risk_level", "low")
    db.flush()
    _ensure_default_subscriptions(db)
    return {"workflows": report, "credentials": {k: v["name"] for k, v in creds.items()}}


DEFAULT_SUBSCRIPTIONS = [("document.processed", "nexus-document-routing"), ("anomaly.detected", "nexus-event-alert")]


def _ensure_default_subscriptions(db: Session) -> None:
    for event_type, key in DEFAULT_SUBSCRIPTIONS:
        wf = db.scalar(select(Workflow).where(Workflow.key == key))
        if wf and not db.scalar(select(EventSubscription).where(EventSubscription.event_type == event_type, EventSubscription.workflow_id == wf.id)):
            db.add(EventSubscription(event_type=event_type, workflow_id=wf.id, enabled=True, filter={}))


def export_workflow(db: Session, workflow: Workflow) -> dict:
    client = N8nClient.from_db(db)
    data = client.get_workflow(workflow.n8n_workflow_id)
    return {k: data.get(k) for k in ("name", "nodes", "connections", "settings")} | {"meta": {"exported_from": "nexus-ai", "n8n_workflow_id": workflow.n8n_workflow_id, "exported_at": utcnow().isoformat()}}


def import_workflow(db: Session, definition: dict, activate: bool = False) -> Workflow:
    if not isinstance(definition.get("nodes"), list) or not isinstance(definition.get("connections"), dict) or not definition.get("name"):
        raise WorkflowError("Invalid workflow definition: name, nodes and connections are required")
    client = N8nClient.from_db(db)
    created = client.create_workflow(definition)
    if activate:
        client.activate(created["id"])
    sync_workflows(db, client)
    return db.scalar(select(Workflow).where(Workflow.n8n_workflow_id == created["id"]))
