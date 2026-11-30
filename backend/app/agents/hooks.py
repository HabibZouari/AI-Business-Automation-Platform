"""Template-specific post-processing when a run completes or fails."""
import uuid

from app.db.session import session_scope
from app.models import EmailMessage


def on_completed(template: str, run_id: uuid.UUID, input: dict, output: dict) -> None:
    if template == "document":
        from app.services.documents import apply_document_result

        apply_document_result(uuid.UUID(input["document_id"]), run_id, output)
    elif template == "reporting" and input.get("report_id"):
        from app.services.reports import apply_report_result

        apply_report_result(uuid.UUID(input["report_id"]), run_id, output)


def on_failed(template: str, run_id: uuid.UUID) -> None:
    with session_scope() as db:
        from app.models import AgentRun

        run = db.get(AgentRun, run_id)
        input = dict(run.input or {}) if run else {}
        error = run.error if run else None
        if template == "email" and input.get("email_id"):
            email = db.get(EmailMessage, uuid.UUID(input["email_id"]))
            if email and email.status in ("received", "processing"):
                email.status = "failed"
    if template == "document" and input.get("document_id"):
        from app.services.documents import mark_document_failed

        mark_document_failed(uuid.UUID(input["document_id"]), error or "Agent run failed")
    elif template == "reporting" and input.get("report_id"):
        from app.services.reports import mark_report_failed

        mark_report_failed(uuid.UUID(input["report_id"]), error or "Agent run failed")
