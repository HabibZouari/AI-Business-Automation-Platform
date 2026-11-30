"""In-app notifications (broadcast or per user), pushed live over WebSocket."""
import uuid
from typing import Optional

from sqlalchemy.orm import Session

from app.db.hooks import on_commit
from app.models import Notification
from app.services import realtime


def notify(
    db: Session,
    title: str,
    body: str = "",
    *,
    severity: str = "info",
    link: Optional[str] = None,
    user_id: Optional[uuid.UUID] = None,
    source: str = "system",
) -> Notification:
    n = Notification(title=title[:300], body=body, severity=severity, link=link, user_id=user_id, source=source)
    db.add(n)
    db.flush()
    data = {"id": str(n.id), "title": n.title, "body": body, "severity": severity, "link": link, "user_id": str(user_id) if user_id else None}
    on_commit(db, lambda: realtime.publish("notification", data))
    return n
