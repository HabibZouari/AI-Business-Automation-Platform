"""Business Reporting agent: agent ⇄ tools (metrics, knowledge) → compose ReportNarrative.

The report service computes a baseline metric snapshot deterministically and passes it in;
the agent may query more metrics. The narrative must only use numbers from tool results.
"""
import json

from langchain_core.messages import HumanMessage
from langgraph.graph import END, START, StateGraph

from app.agents.context import RunContext
from app.agents.graphs.common import LoopState, final_answer, make_agent_node, make_tools_node, route_after_agent, structured_call
from app.agents.schemas import ReportNarrative
from app.agents.tools.registry import get_tools_for


def initial_messages(ctx: RunContext) -> list:
    period = ctx.input.get("period") or {}
    snapshot = ctx.input.get("metrics")
    task = ctx.input.get("task") or "Produce a business performance report for the period."
    text = [f"{task}\nPeriod: {period.get('start', '?')} to {period.get('end', '?')}."]
    if snapshot:
        text.append("Baseline metrics computed by the platform for this period and the previous period:\n" + json.dumps(snapshot, default=str)[:12000])
    text.append(
        "Investigate anything notable with the tools (e.g. timeseries for trends, breakdowns). Then give a short analysis. "
        "Only use numbers that appear in the data above or in tool results."
    )
    return [HumanMessage("\n\n".join(text))]


def build(ctx: RunContext, checkpointer):
    specs = get_tools_for(ctx.tools, ctx.template)
    g = StateGraph(LoopState)
    g.add_node("agent", make_agent_node(ctx, specs))
    g.add_node("tools", make_tools_node(ctx, specs))

    def compose(state: LoopState) -> dict:
        narrative = structured_call(
            ctx,
            ReportNarrative,
            [
                *state["messages"],
                HumanMessage(
                    "Write the final report as a ReportNarrative. Every highlight must reference the metric it is based on. "
                    "List data limitations (e.g. small sample sizes, missing data). Do not include predictions presented as facts."
                ),
            ],
            "compose_report",
        )
        return {"final": {"narrative": narrative.model_dump(mode="json"), "analysis_notes": final_answer(state)}}

    g.add_node("compose", compose)
    g.add_edge(START, "agent")
    g.add_conditional_edges("agent", route_after_agent, {"tools": "tools", "done": "compose"})
    g.add_edge("tools", "agent")
    g.add_edge("compose", END)
    return g.compile(checkpointer=checkpointer)


def initial_state(ctx: RunContext) -> dict:
    return {"messages": initial_messages(ctx), "iterations": 0, "data": {}}
