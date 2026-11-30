"""Operational commands: `python -m app.cli bootstrap | create-admin`.

`bootstrap` is idempotent and runs at API start-up: it prepares the LangGraph checkpoint
tables and seeds defaults (system agents, approval rules, settings) without overwriting
anything a user has changed.
"""
import argparse
import logging
import sys

from app.core.config import settings
from app.core.logging import configure_logging

log = logging.getLogger("nexus.cli")


def bootstrap() -> None:
    from app.services.bootstrap import run_bootstrap

    run_bootstrap()


def create_admin(email: str, password: str, name: str) -> None:
    from sqlalchemy import select

    from app.core.security import hash_password
    from app.db.session import session_scope
    from app.models import User

    with session_scope() as db:
        if db.scalar(select(User).where(User.email == email.lower())):
            print("user exists")
            return
        db.add(User(email=email.lower(), full_name=name, hashed_password=hash_password(password), role="admin"))
    print("admin created")


N8N_KEY_SCOPES = [
    "workflow:create", "workflow:read", "workflow:update", "workflow:delete", "workflow:list", "workflow:activate", "workflow:deactivate",
    "workflow:export", "workflow:import", "execution:read", "execution:list", "execution:retry", "credential:create", "credential:read",
    "credential:list", "credential:update", "tag:create", "tag:read", "tag:list", "tag:update", "workflowTags:update", "workflowTags:list",
]


def n8n_bootstrap(email: str, password: str, install_pack: bool) -> None:
    """Local-development convenience: creates the n8n owner (first run only), creates a scoped
    API key and stores it ENCRYPTED in Nexus. The key is never printed.

    Uses n8n's internal REST endpoints (/rest/owner/setup, /rest/login, /rest/api-keys). For
    production, create the API key in the n8n UI and paste it in Integrations > n8n instead.
    """
    import httpx

    from app.db.session import session_scope
    from app.services.integrations import get_integration, record_check, save_integration

    with session_scope() as db:
        base = get_integration(db, "n8n").config.get("base_url") or settings.n8n_base_url
    with httpx.Client(base_url=base.rstrip("/"), timeout=20) as http:
        status = http.get("/rest/settings").json()["data"]["userManagement"]
        if status.get("showSetupOnFirstLoad"):
            r = http.post("/rest/owner/setup", json={"email": email, "firstName": "Nexus", "lastName": "Admin", "password": password})
            r.raise_for_status()
            print("n8n owner account created")
        r = http.post("/rest/login", json={"emailOrLdapLoginId": email, "password": password})
        if r.status_code != 200:
            raise SystemExit(f"n8n login failed (HTTP {r.status_code}); check the owner email/password")
        listing = http.get("/rest/api-keys").json().get("data", [])
        keys = listing.get("items", []) if isinstance(listing, dict) else listing
        for key in keys:
            if isinstance(key, dict) and key.get("label") == "nexus-ai":
                http.delete(f"/rest/api-keys/{key['id']}")  # rotate
        r = http.post("/rest/api-keys", json={"label": "nexus-ai", "expiresAt": None, "scopes": N8N_KEY_SCOPES})
        r.raise_for_status()
        raw_key = r.json()["data"]["rawApiKey"]
    with session_scope() as db:
        current = get_integration(db, "n8n").config
        save_integration(db, "n8n", {**current, "base_url": base}, {"api_key": raw_key}, True)
        record_check(db, "n8n", True, "API key created by n8n-bootstrap", 0, action="bootstrap")
    print("n8n API key created and stored encrypted in Nexus (Integrations > n8n)")
    if install_pack:
        from app.services.workflows import install_pack as _install

        with session_scope() as db:
            result = _install(db, activate=True)
        for wf in result["workflows"]:
            print(f"  {wf['action']:8} {wf['key']:28} n8n id {wf['n8n_id']}  active={wf['active']}")


def main(argv=None) -> int:
    configure_logging(settings.log_level)
    parser = argparse.ArgumentParser(prog="nexus")
    sub = parser.add_subparsers(dest="cmd", required=True)
    sub.add_parser("bootstrap")
    ca = sub.add_parser("create-admin")
    ca.add_argument("--email", required=True)
    ca.add_argument("--password", required=True)
    ca.add_argument("--name", default="Administrator")
    nb = sub.add_parser("n8n-bootstrap", help="create n8n owner/API key for local development and install the workflow pack")
    nb.add_argument("--email", required=True)
    nb.add_argument("--password", required=True)
    nb.add_argument("--no-pack", action="store_true")
    args = parser.parse_args(argv)
    if args.cmd == "bootstrap":
        bootstrap()
    elif args.cmd == "n8n-bootstrap":
        n8n_bootstrap(args.email, args.password, not args.no_pack)
    elif args.cmd == "create-admin":
        create_admin(args.email, args.password, args.name)
    return 0


if __name__ == "__main__":
    sys.exit(main())
