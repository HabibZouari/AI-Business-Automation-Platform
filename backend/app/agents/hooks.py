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


def callback_payload(template: str, input: dict, status: str, output: dict | None) -> dict:
    """Body POSTed to the waiting n8n execution when a run finishes."""
    payload: dict = {"stage": status}
    output = output or {}
    if template == "reporting" and input.get("report_id"):
        from app.services.reports import callback_payload as report_payload

        payload["report"] = report_payload(uuid.UUID(input["report_id"]))
    elif output.get("structured"):
        assessment = dict(output["structured"])
        if input.get("output_schema") == "event_assessment" and assessment.get("severity") in ("high", "critical"):
            # Deterministic policy: high/critical events always alert, whatever the model said.
            assessment["notify"] = True
        payload["assessment"] = assessment
    elif template == "email":
        payload["email_id"] = input.get("email_id")
        payload["analysis"] = output.get("analysis")
    else:
        payload["answer"] = output.get("answer")
    return payload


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
