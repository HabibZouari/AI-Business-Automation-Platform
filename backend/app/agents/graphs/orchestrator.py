"""Central orchestration: plan → delegate (sequentially, results flow forward) → synthesize."""
import json

from langchain_core.messages import HumanMessage
from langgraph.graph import END, START, StateGraph
from sqlalchemy import select

from app.agents.context import RunContext, record_step, timed, usage_of
from app.agents.graphs.common import LoopState, structured_call, system_prompt
from app.agents.schemas import RoutingPlan
from app.db.session import session_scope
from app.models import Agent
from app.services.llm import get_chat_model
from langchain_core.messages import SystemMessage

DELEGATABLE_TEMPLATES = ("email", "reporting", "operations", "custom")


def available_agents() -> list[dict]:
    with session_scope() as db:
        rows = db.scalars(select(Agent).where(Agent.enabled.is_(True), Agent.template.in_(DELEGATABLE_TEMPLATES))).all()
        # The email agent needs an email record; it is delegated only via its tools-based sibling templates.
        return [{"slug": a.slug, "name": a.name, "role": a.role, "description": a.description} for a in rows if a.template != "email"]


def build(ctx: RunContext, checkpointer):
    task = ctx.input.get("task") or ""

    def plan(state: LoopState) -> dict:
        agents = available_agents()
        if not agents:
            raise ValueError("No enabled agents are available for delegation")
        parsed = structured_call(
            ctx,
            RoutingPlan,
            [HumanMessage(f"Task:\n{task}\n\nAvailable agents:\n{json.dumps(agents, indent=1)}\n\nPlan which agents should handle which sub-tasks (at most {min(4, ctx.max_steps)} steps).")],
            "plan",
        )
        valid = {a["slug"] for a in agents}
        steps = [s.model_dump() for s in parsed.steps if s.agent_slug in valid][: min(4, ctx.max_steps)]
        if not steps:
            raise ValueError("The plan did not reference any available agent")
        return {"data": {"plan": {"reasoning": parsed.reasoning, "steps": steps}, "results": []}}

    def delegate(state: LoopState) -> dict:
        from app.agents.runtime import run_child_agent

        results = []
        for step in state["data"]["plan"]["steps"]:
            prior = "\n".join(f"- {r['agent']}: {str(r.get('answer'))[:1500]}" for r in results)
            sub_task = step["task"] + (f"\n\nResults from earlier steps:\n{prior}" if prior else "")
            results.append(run_child_agent(ctx, step["agent_slug"], sub_task))
        return {"data": {"results": results}}

    def synthesize(state: LoopState) -> dict:
        llm = get_chat_model(ctx.llm_cfg, ctx.model, ctx.temperature)
        results = state["data"]["results"]
        with timed() as t:
            msg = llm.invoke(
                [
                    SystemMessage(system_prompt(ctx)),
                    HumanMessage(f"Original task:\n{task}\n\nResults from agents:\n{json.dumps(results, default=str)[:12000]}\n\nWrite the final answer for the user. Mention any step that failed or awaits approval."),
                ]
            )
        record_step(ctx.run_id, "llm", "synthesize", output={"content": str(msg.content)[:3000]}, duration_ms=t["ms"], tokens=usage_of(msg))
        return {"final": {"answer": str(msg.content), "plan": state["data"]["plan"], "delegations": results}}

    g = StateGraph(LoopState)
    g.add_node("plan", plan)
    g.add_node("delegate", delegate)
    g.add_node("synthesize", synthesize)
    g.add_edge(START, "plan")
    g.add_edge("plan", "delegate")
    g.add_edge("delegate", "synthesize")
    g.add_edge("synthesize", END)
    return g.compile(checkpointer=checkpointer)


def initial_state(ctx: RunContext) -> dict:
    return {"messages": [], "iterations": 0, "data": {}}
