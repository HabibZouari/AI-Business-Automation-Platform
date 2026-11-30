"""n8n client: public REST API (management) and webhook triggering.

Nexus never re-implements n8n's editor or engine. It manages workflows through n8n's
public API (X-N8N-API-KEY) and runs them through their webhook triggers, authenticated with
a shared header credential that n8n's Webhook nodes verify.
"""
import logging
import time
from typing import Any, Optional

import httpx
from sqlalchemy.orm import Session

from app.core.config import settings
from app.services.integrations import get_integration

log = logging.getLogger(__name__)


class N8nError(RuntimeError):
    def __init__(self, message: str, status: Optional[int] = None):
        super().__init__(message)
        self.status = status


class N8nNotConfigured(N8nError):
    pass


class N8nClient:
    def __init__(self, base_url: str, api_key: str, webhook_base_url: Optional[str] = None, timeout: float = 20.0):
        self.base_url = base_url.rstrip("/")
        self.api_key = api_key
        self.webhook_base_url = (webhook_base_url or base_url).rstrip("/")
        self.timeout = timeout

    @classmethod
    def from_db(cls, db: Session, require_key: bool = True) -> "N8nClient":
        eff = get_integration(db, "n8n")
        if not eff.enabled:
            raise N8nNotConfigured("The n8n integration is disabled.")
        base = eff.config.get("base_url") or settings.n8n_base_url
        key = eff.secrets.get("api_key", "")
        if require_key and not key:
            raise N8nNotConfigured("n8n API key is not configured (Integrations > n8n).")
        return cls(base, key, eff.config.get("webhook_base_url") or base)

    # --- low level ----------------------------------------------------------------------

    def _request(self, method: str, path: str, *, params=None, json=None, retries: int = 2) -> Any:
        url = f"{self.base_url}/api/v1{path}"
        last_exc: Exception | None = None
        for attempt in range(retries + 1):
            try:
                resp = httpx.request(method, url, params=params, json=json, headers={"X-N8N-API-KEY": self.api_key, "Accept": "application/json"}, timeout=self.timeout)
            except (httpx.ConnectError, httpx.ReadTimeout, httpx.RemoteProtocolError) as exc:
                last_exc = exc
                time.sleep(0.5 * (2**attempt))
                continue
            if resp.status_code >= 500 and attempt < retries:
                time.sleep(0.5 * (2**attempt))
                continue
            if resp.status_code == 401:
                raise N8nError("n8n rejected the API key (401). Create a new key in n8n Settings > n8n API.", 401)
            if resp.status_code >= 400:
                try:
                    detail = resp.json().get("message") or resp.text
                except ValueError:
                    detail = resp.text
                raise N8nError(f"n8n API {method} {path} failed ({resp.status_code}): {str(detail)[:500]}", resp.status_code)
            if not resp.content:
                return None
            return resp.json()
        raise N8nError(f"n8n unreachable at {self.base_url}: {last_exc.__class__.__name__ if last_exc else 'unknown'}")

    def _paginate(self, path: str, params: dict | None = None, max_pages: int = 20) -> list[dict]:
        params = dict(params or {})
        params.setdefault("limit", 100)
        items: list[dict] = []
        for _ in range(max_pages):
            data = self._request("GET", path, params=params)
            items.extend(data.get("data", []))
            cursor = data.get("nextCursor")
            if not cursor:
                break
            params["cursor"] = cursor
        return items

    # --- health ---------------------------------------------------------------------------

    def healthz(self) -> bool:
        try:
            return httpx.get(f"{self.base_url}/healthz", timeout=5).status_code == 200
        except httpx.HTTPError:
            return False

    def test(self) -> str:
        if not self.healthz():
            raise N8nError(f"n8n is not reachable at {self.base_url}")
        workflows = self._request("GET", "/workflows", params={"limit": 1})
        count = len(workflows.get("data", []))
        return f"Connected to n8n at {self.base_url}; API key valid ({'workflows found' if count else 'no workflows yet'})."

    # --- workflows ------------------------------------------------------------------------

    def list_workflows(self) -> list[dict]:
        return self._paginate("/workflows")

    def get_workflow(self, workflow_id: str) -> dict:
        return self._request("GET", f"/workflows/{workflow_id}")

    def create_workflow(self, definition: dict) -> dict:
        allowed = {k: definition[k] for k in ("name", "nodes", "connections", "settings", "staticData") if k in definition}
        allowed.setdefault("settings", {"executionOrder": "v1"})
        return self._request("POST", "/workflows", json=allowed)

    def update_workflow(self, workflow_id: str, definition: dict) -> dict:
        allowed = {k: definition[k] for k in ("name", "nodes", "connections", "settings", "staticData") if k in definition}
        allowed.setdefault("settings", {"executionOrder": "v1"})
        return self._request("PUT", f"/workflows/{workflow_id}", json=allowed)

    def activate(self, workflow_id: str) -> dict:
        return self._request("POST", f"/workflows/{workflow_id}/activate")

    def deactivate(self, workflow_id: str) -> dict:
        return self._request("POST", f"/workflows/{workflow_id}/deactivate")

    def delete_workflow(self, workflow_id: str) -> None:
        self._request("DELETE", f"/workflows/{workflow_id}")

    def set_workflow_tags(self, workflow_id: str, tag_ids: list[str]) -> None:
        self._request("PUT", f"/workflows/{workflow_id}/tags", json=[{"id": t} for t in tag_ids])

    def ensure_tag(self, name: str) -> str:
        for tag in self._paginate("/tags"):
            if tag["name"] == name:
                return tag["id"]
        return self._request("POST", "/tags", json={"name": name})["id"]

    # --- executions -----------------------------------------------------------------------

    def list_executions(self, workflow_id: Optional[str] = None, limit: int = 100, status: Optional[str] = None) -> list[dict]:
        params: dict[str, Any] = {"limit": min(limit, 250)}
        if workflow_id:
            params["workflowId"] = workflow_id
        if status:
            params["status"] = status
        data = self._request("GET", "/executions", params=params)
        return data.get("data", [])

    def get_execution(self, execution_id: str, include_data: bool = False) -> dict:
        return self._request("GET", f"/executions/{execution_id}", params={"includeData": str(include_data).lower()})

    # --- credentials ----------------------------------------------------------------------

    def create_credential(self, name: str, type_: str, data: dict) -> dict:
        return self._request("POST", "/credentials", json={"name": name, "type": type_, "data": data})

    def list_credentials(self) -> list[dict]:
        return self._paginate("/credentials")

    def update_credential(self, credential_id: str, name: str, type_: str, data: dict) -> dict:
        return self._request("PATCH", f"/credentials/{credential_id}", json={"name": name, "type": type_, "data": data})

    def credential_schema(self, type_: str) -> dict:
        return self._request("GET", f"/credentials/schema/{type_}")

    # --- webhooks -------------------------------------------------------------------------

    def call_webhook(self, path: str, payload: dict, method: str = "POST", timeout: float = 30.0) -> tuple[int, Any]:
        url = f"{self.webhook_base_url}/webhook/{path.lstrip('/')}"
        headers = {"X-Nexus-Webhook-Secret": settings.webhook_secret, "Content-Type": "application/json"}
        try:
            resp = httpx.request(method.upper(), url, json=payload if method.upper() != "GET" else None, params=payload if method.upper() == "GET" else None, headers=headers, timeout=timeout)
        except httpx.HTTPError as exc:
            raise N8nError(f"Could not reach n8n webhook {path}: {exc.__class__.__name__}")
        try:
            body = resp.json()
        except ValueError:
            body = resp.text
        if resp.status_code == 404:
            raise N8nError(f"n8n webhook '{path}' is not registered — is the workflow active?", 404)
        if resp.status_code in (401, 403):
            raise N8nError("n8n rejected the webhook credentials (check the 'Nexus Webhook Auth' credential).", resp.status_code)
        if resp.status_code >= 400:
            raise N8nError(f"n8n webhook '{path}' returned HTTP {resp.status_code}: {str(body)[:300]}", resp.status_code)
        return resp.status_code, body
