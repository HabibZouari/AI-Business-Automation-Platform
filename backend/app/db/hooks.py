"""Run callbacks only after the surrounding transaction commits.

Used to enqueue Celery tasks / publish realtime events so workers never observe rows that
are not yet committed (and nothing is published for rolled-back work).
"""
import logging
from typing import Callable

from sqlalchemy import event
from sqlalchemy.orm import Session

log = logging.getLogger(__name__)
_KEY = "nexus_post_commit"


def on_commit(db: Session, fn: Callable[[], None]) -> None:
    db.info.setdefault(_KEY, []).append(fn)


@event.listens_for(Session, "after_commit")
def _run_post_commit(session: Session) -> None:
    callbacks = session.info.pop(_KEY, [])
    for fn in callbacks:
        try:
            fn()
        except Exception:  # never break the request because a side channel failed
            log.exception("post-commit callback failed")


@event.listens_for(Session, "after_rollback")
def _drop_post_commit(session: Session) -> None:
    session.info.pop(_KEY, None)
