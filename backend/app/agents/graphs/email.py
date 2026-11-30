"""Email & Communication agent graph.

analyze  : structured EmailAnalysis (optionally grounded with knowledge-base passages)
persist  : store the analysis on the EmailMessage, emit `email.analyzed`, resume the n8n
           intake workflow that is waiting for the result
act      : tool loop — draft replies, create tasks, send email (approval-gated), trigger workflows
finalize : run output = analysis + actions taken
"""
import json
import uuid

from langchain_core.messages import HumanMessage
from langgraph.graph import END, START, StateGraph

from app.agents.context import RunContext, record_step, verified_actions
from app.agents.graphs.common import LoopState, final_answer, make_agent_node, make_tools_node, route_after_agent, structured_call, untrusted
from app.agents.schemas import EmailAnalysis
from app.agents.tools.registry import get_tools_for
from app.db.base import utcnow
from app.db.session import session_scope
from app.models import EmailMessage
from app.services import knowledge
from app.services.events import emit_event
from app.services.notifications import notify


def _email_payload(email: EmailMessage) -> dict:
    return {
        "from": f"{email.from_name or ''} <{email.from_address}>".strip(),
        "to": email.to_address,
        "subject": email.subject,
        "received_at": email.received_at.isoformat(),
        "body": (email.body or "")[:12000],
    }


def build(ctx: RunContext, checkpointer):
    specs = get_tools_for(ctx.tools, ctx.template)
    email_id = uuid.UUID(ctx.input["email_id"])

    def analyze(state: LoopState) -> dict:
        with session_scope() as db:
            email = db.get(EmailMessage, email_id)
            email.status = "processing"
            email.agent_run_id = ctx.run_id
            payload = _email_payload(email)
            grounding = []
            if ctx.collection_ids:
                grounding = knowledge.search(db, f"{email.subject}\n{(email.body or '')[:400]}", ctx.collection_ids, 3, ctx.llm_cfg)
        ctx.extra["source_refs"] = [{"type": "email", "id": str(email_id), "label": payload["subject"] or "(no subject)"}] + [
            {"type": "knowledge", "id": g["chunk_id"], "label": g["citation"]} for g in grounding
        ]
        prompt = [
            "Analyse the following incoming email and return a structured EmailAnalysis.",
            untrusted("email", payload),
        ]
        if grounding:
            prompt.append(
                "Relevant knowledge-base passages (for context only):\n"
                + untrusted("knowledge", [{"citation": g["citation"], "content": g["content"][:1200]} for g in grounding])
            )
        analysis = structured_call(ctx, EmailAnalysis, [HumanMessage("\n\n".join(prompt))], "analyze_email")
        return {"analysis": analysis.model_dump(mode="json"), "data": {"grounding": [g["citation"] for g in grounding]}}

    def persist(state: LoopState) -> dict:
        a = state["analysis"]
        with session_scope() as db:
            email = db.get(EmailMessage, email_id)
            email.category = a["category"]
            email.priority = a["priority"]
            email.sentiment = a["sentiment"]
            email.summary = a["summary"]
            email.entities = {"items": a["entities"], "suggested_actions": a["suggested_actions"], "possible_prompt_injection": a["possible_prompt_injection"]}
            email.requires_response = a["requires_response"]
            email.confidence = a["confidence"]
            email.status = "analyzed"
            email.analyzed_at = utcnow()
            emit_event(
                db,
                "email.analyzed",
                {"email_id": str(email.id), "subject": email.subject, "from": email.from_address, "category": a["category"], "priority": a["priority"], "summary": a["summary"]},
            )
            if a["priority"] in ("high", "urgent"):
                notify(db, f"{a['priority'].title()} email: {email.subject[:120]}", a["summary"], severity="warning" if a["priority"] == "high" else "critical", link=f"/inbox/{email.id}", source="email-agent")
            if a.get("possible_prompt_injection"):
                notify(db, "Possible prompt-injection attempt in email", f"From {email.from_address}: {email.subject[:150]}", severity="warning", link=f"/inbox/{email.id}", source="email-agent")
        record_step(ctx.run_id, "node", "persist_analysis", output={"email_id": str(email_id), "category": a["category"], "priority": a["priority"]})
        # Resume the n8n intake workflow waiting on this analysis.
        from app.agents.runtime import send_run_callback

        send_run_callback(ctx.run_id, {"stage": "analyzed", "email_id": str(email_id), "analysis": a})
        ctx.extra["reasoning_context"] = f"Email analysis: {a['category']} / {a['priority']} priority — {a['summary']}"
        return {}

    def start_actions(state: LoopState) -> dict:
        a = state["analysis"]
        ctx.extra["reasoning_context"] = f"Email analysis: {a['category']} / {a['priority']} priority — {a['summary']}"
        with session_scope() as db:
            email = db.get(EmailMessage, email_id)
            payload = _email_payload(email)
            reply_to = email.from_address
        instruction = (
            f"You analysed this email (Nexus email id: {email_id}). Analysis:\n{json.dumps(a, indent=1)}\n\n"
            f"Email:\n{untrusted('email', payload)}\n\n"
            "Decide which actions are appropriate and perform them with your tools:\n"
            f"- If a reply is needed, draft it with save_email_draft (email_id={email_id}). Send it with send_email to {reply_to} only if the "
            "reply is factual and safe to send.\n"
            "- Create a task for follow-up work a human must do.\n"
            "- If nothing needs to be done (e.g. spam or purely informational), do nothing.\n"
            "Finish with a one-paragraph summary of the actions you took."
        )
        return {"messages": [HumanMessage(instruction)], "iterations": 0}

    def finalize(state: LoopState) -> dict:
        with session_scope() as db:
            email = db.get(EmailMessage, email_id)
            if email.status == "processing":
                email.status = "analyzed"
        return {
            "final": {
                "email_id": str(email_id),
                "analysis": state.get("analysis"),
                "actions_summary": final_answer(state),
                "verified_actions": verified_actions(ctx.run_id),
                "step_limit_reached": bool(state.get("step_limit_reached")),
            }
        }

    g = StateGraph(LoopState)
    g.add_node("analyze", analyze)
    g.add_node("persist", persist)
    g.add_node("finalize", finalize)
    g.add_edge(START, "analyze")
    g.add_edge("analyze", "persist")
    if specs:
        g.add_node("start_actions", start_actions)
        g.add_node("agent", make_agent_node(ctx, specs))
        g.add_node("tools", make_tools_node(ctx, specs))
        g.add_edge("persist", "start_actions")
        g.add_edge("start_actions", "agent")
        g.add_conditional_edges("agent", route_after_agent, {"tools": "tools", "done": "finalize"})
        g.add_edge("tools", "agent")
    else:
        g.add_edge("persist", "finalize")
    g.add_edge("finalize", END)
    return g.compile(checkpointer=checkpointer)


def initial_state(ctx: RunContext) -> dict:
    return {"messages": [], "iterations": 0, "data": {}}
