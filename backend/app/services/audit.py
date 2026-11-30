"""Audit log writer. Callers commit the surrounding transaction."""
from typing import Any, Optional

from sqlalchemy.orm import Session

from app.db.base import utcnow
from app.models import AuditLog, User


def audit(
    db: Session,
    action: str,
    *,
    user: Optional[User] = None,
    actor_type: str = "user",
    actor_id: Optional[str] = None,
    actor_label: Optional[str] = None,
    resource_type: Optional[str] = None,
    resource_id: Any = None,
    details: Optional[dict] = None,
    ip: Optional[str] = None,
) -> AuditLog:
    entry = AuditLog(
        created_at=utcnow(),
        actor_type=actor_type if user is None else "user",
        actor_id=str(user.id) if user else actor_id,
        actor_label=user.email if user else actor_label,
        action=action,
        resource_type=resource_type,
        resource_id=str(resource_id) if resource_id is not None else None,
        details=details or {},
        ip=ip,
    )
    db.add(entry)
    return entry
