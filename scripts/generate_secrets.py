"""Creates `.env` from `.env.example`, filling every `change-me` value with a fresh secret.

Usage:  python scripts/generate_secrets.py [--force]
"""
import base64
import os
import secrets
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def fernet_key() -> str:
    return base64.urlsafe_b64encode(os.urandom(32)).decode()


def main() -> int:
    target = ROOT / ".env"
    if target.exists() and "--force" not in sys.argv:
        print(".env already exists (use --force to overwrite)")
        return 1
    pg_password = secrets.token_urlsafe(18)
    lines = []
    for line in (ROOT / ".env.example").read_text(encoding="utf-8").splitlines():
        if line.startswith("NEXUS_ENCRYPTION_KEY="):
            line = f"NEXUS_ENCRYPTION_KEY={fernet_key()}"
        elif line.startswith("POSTGRES_PASSWORD="):
            line = f"POSTGRES_PASSWORD={pg_password}"
        elif line.startswith("DATABASE_URL="):
            line = line.replace("change-me", pg_password)
        elif "=change-me" in line:
            key = line.split("=", 1)[0]
            line = f"{key}={secrets.token_urlsafe(32)}"
        lines.append(line)
    target.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"wrote {target}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
