"""Deterministic validation of extracted document data.

The LLM extracts; these rules check. Issues have a severity:
  error   — data is missing or inconsistent and must be fixed before approval
  warning — suspicious but possibly fine (e.g. overdue invoice)
"""
from datetime import date
from typing import Any

from app.agents.schemas import REQUIRED_FIELDS

TOLERANCE = 0.02  # currency rounding tolerance


def _parse_date(value: Any) -> date | None:
    if not value or not isinstance(value, str):
        return None
    try:
        return date.fromisoformat(value[:10])
    except ValueError:
        return None


def _num(value: Any) -> float | None:
    try:
        return float(value) if value is not None else None
    except (TypeError, ValueError):
        return None


def validate(doc_type: str, data: dict) -> list[dict]:
    issues: list[dict] = []

    def add(field: str, severity: str, message: str) -> None:
        issues.append({"field": field, "severity": severity, "message": message})

    for field in REQUIRED_FIELDS.get(doc_type, []):
        value = data.get(field)
        if value in (None, "", []):
            add(field, "error", f"Required field '{field}' is missing.")

    for field in ("issue_date", "due_date", "date", "order_date", "delivery_date", "effective_date", "expiration_date"):
        raw = data.get(field)
        if raw and _parse_date(raw) is None:
            add(field, "error", f"'{field}' is not a valid ISO date: {raw!r}.")

    currency = data.get("currency")
    if currency and (not isinstance(currency, str) or len(currency) != 3 or not currency.isalpha()):
        add("currency", "warning", f"Currency '{currency}' is not an ISO 4217 code.")

    total, subtotal, tax = _num(data.get("total")), _num(data.get("subtotal")), _num(data.get("tax"))
    if total is not None and total < 0:
        add("total", "warning", "Total is negative (credit note?).")
    if total is not None and subtotal is not None and tax is not None and abs(subtotal + tax - total) > max(TOLERANCE, abs(total) * 0.001):
        add("total", "error", f"Subtotal ({subtotal}) + tax ({tax}) = {round(subtotal + tax, 2)} does not match total ({total}).")

    items = data.get("line_items") or []
    amounts = [_num(i.get("amount")) for i in items if isinstance(i, dict)]
    if items and all(a is not None for a in amounts):
        items_sum = round(sum(amounts), 2)
        reference = subtotal if subtotal is not None else (total if tax in (None, 0) else None)
        if reference is not None and abs(items_sum - reference) > max(TOLERANCE, abs(reference) * 0.001):
            add("line_items", "error", f"Line items sum to {items_sum} but {'subtotal' if subtotal is not None else 'total'} is {reference}.")
    for idx, item in enumerate(items):
        if not isinstance(item, dict):
            continue
        q, p, a = _num(item.get("quantity")), _num(item.get("unit_price")), _num(item.get("amount"))
        if q is not None and p is not None and a is not None and abs(q * p - a) > max(TOLERANCE, abs(a) * 0.001):
            add(f"line_items[{idx}]", "warning", f"Quantity × unit price ({round(q * p, 2)}) differs from amount ({a}).")

    issue_d, due_d = _parse_date(data.get("issue_date")), _parse_date(data.get("due_date"))
    if issue_d and due_d and due_d < issue_d:
        add("due_date", "error", "Due date is before the issue date.")
    if due_d and due_d < date.today():
        add("due_date", "warning", f"Invoice was due on {due_d.isoformat()} (overdue).")
    if issue_d and issue_d > date.today():
        add("issue_date", "warning", "Issue date is in the future.")

    eff, exp = _parse_date(data.get("effective_date")), _parse_date(data.get("expiration_date"))
    if eff and exp and exp < eff:
        add("expiration_date", "error", "Contract expires before it becomes effective.")
    if exp and exp < date.today():
        add("expiration_date", "warning", "Contract has expired.")
    if doc_type == "contract" and data.get("signatures_present") is False:
        add("signatures_present", "warning", "No signatures detected.")
    if doc_type == "contract" and len(data.get("parties") or []) == 1:
        add("parties", "warning", "Only one party identified.")
    return issues


def has_errors(issues: list[dict]) -> bool:
    return any(i.get("severity") == "error" for i in issues)
