from typing import Any

from sqlalchemy.orm import Session

from app.db.base import utcnow
from app.models import AppSetting
from app.services.bootstrap import DEFAULT_SETTINGS


def get_setting(db: Session, key: str) -> Any:
    row = db.get(AppSetting, key)
    if row is not None:
        return row.value
    return DEFAULT_SETTINGS.get(key)


def set_setting(db: Session, key: str, value: Any) -> None:
    row = db.get(AppSetting, key)
    if row is None:
        db.add(AppSetting(key=key, value=value, updated_at=utcnow()))
        db.flush()
    else:
        row.value = value
        row.updated_at = utcnow()


def internal_domains(db: Session) -> list[str]:
    return [d.lower().strip() for d in (get_setting(db, "internal_email_domains") or {}).get("domains", []) if d.strip()]
