"""Document Intelligence pipeline graph: classify → extract → validate → persist.

Text extraction/OCR happens before the graph (documents service) so the graph only works
with text. Extraction uses a type-specific pydantic schema; validation is deterministic.
"""
import uuid

from langchain_core.messages import HumanMessage
from langgraph.graph import END, START, StateGraph

from app.agents.context import RunContext, record_step
from app.agents.graphs.common import LoopState, structured_call, untrusted
from app.agents.schemas import EXTRACTION_SCHEMAS, DocumentClassification
from app.db.session import session_scope
from app.models import Document
from app.services import document_validation

MAX_CHARS = 15000


def build(ctx: RunContext, checkpointer):
    document_id = uuid.UUID(ctx.input["document_id"])

    def _text() -> tuple[str, str]:
        with session_scope() as db:
            d = db.get(Document, document_id)
            return d.filename, (d.text or "")[:MAX_CHARS]

    def classify(state: LoopState) -> dict:
        filename, text = _text()
        if not text.strip():
            raise ValueError("Document has no extractable text")
        result = structured_call(
            ctx,
            DocumentClassification,
            [HumanMessage(f"Classify this business document.\nFilename: {filename}\n\n{untrusted('document', text[:6000])}")],
            "classify_document",
        )
        return {"data": {"classification": result.model_dump(mode="json")}}

    def extract(state: LoopState) -> dict:
        doc_type = state["data"]["classification"]["doc_type"]
        schema = EXTRACTION_SCHEMAS[doc_type]
        filename, text = _text()
        result = structured_call(
            ctx,
            schema,
            [
                HumanMessage(
                    f"Extract the fields of this {doc_type.replace('_', ' ')} into {schema.__name__}. Use null for missing values. "
                    f"Do not compute values that are not printed in the document.\nFilename: {filename}\n\n{untrusted('document', text)}"
                )
            ],
            f"extract_{doc_type}",
        )
        return {"data": {"extracted": result.model_dump(mode="json")}}

    def validate(state: LoopState) -> dict:
        doc_type = state["data"]["classification"]["doc_type"]
        issues = document_validation.validate(doc_type, state["data"]["extracted"])
        record_step(ctx.run_id, "node", "validate", output={"issues": issues})
        return {"data": {"issues": issues}}

    def persist(state: LoopState) -> dict:
        data = state["data"]
        return {
            "final": {
                "document_id": str(document_id),
                "classification": data["classification"],
                "extracted": data["extracted"],
                "issues": data["issues"],
                "has_errors": document_validation.has_errors(data["issues"]),
            }
        }

    g = StateGraph(LoopState)
    g.add_node("classify", classify)
    g.add_node("extract", extract)
    g.add_node("validate", validate)
    g.add_node("persist", persist)
    g.add_edge(START, "classify")
    g.add_edge("classify", "extract")
    g.add_edge("extract", "validate")
    g.add_edge("validate", "persist")
    g.add_edge("persist", END)
    return g.compile(checkpointer=checkpointer)


def initial_state(ctx: RunContext) -> dict:
    return {"messages": [], "iterations": 0, "data": {}}
