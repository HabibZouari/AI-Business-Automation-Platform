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


def main(argv=None) -> int:
    configure_logging(settings.log_level)
    parser = argparse.ArgumentParser(prog="nexus")
    sub = parser.add_subparsers(dest="cmd", required=True)
    sub.add_parser("bootstrap")
    ca = sub.add_parser("create-admin")
    ca.add_argument("--email", required=True)
    ca.add_argument("--password", required=True)
    ca.add_argument("--name", default="Administrator")
    args = parser.parse_args(argv)
    if args.cmd == "bootstrap":
        bootstrap()
    elif args.cmd == "create-admin":
        create_admin(args.email, args.password, args.name)
    return 0


if __name__ == "__main__":
    sys.exit(main())
