"""Generic tool-using agent: agent ⇄ tools → finalize (operations, custom, event analysis)."""
from langchain_core.messages import HumanMessage
from langgraph.graph import END, START, StateGraph

from app.agents.context import RunContext, verified_actions
from app.agents.graphs.common import LoopState, final_answer, make_agent_node, make_tools_node, route_after_agent, structured_call, untrusted
from app.agents.schemas import EventAssessment
from app.agents.tools.registry import get_tools_for

OUTPUT_SCHEMAS = {"event_assessment": EventAssessment}


def initial_messages(ctx: RunContext) -> list:
    task = ctx.input.get("task") or ctx.input.get("message") or "No task provided."
    parts = [str(task)]
    if ctx.input.get("context"):
        parts.append("Context provided with the request:\n" + untrusted("request-context", ctx.input["context"]))
    return [HumanMessage("\n\n".join(parts))]


def build(ctx: RunContext, checkpointer):
    specs = get_tools_for(ctx.tools, ctx.template)
    g = StateGraph(LoopState)
    g.add_node("agent", make_agent_node(ctx, specs))
    g.add_node("tools", make_tools_node(ctx, specs))

    def finalize(state: LoopState) -> dict:
        answer = final_answer(state)
        output = {"answer": answer, "step_limit_reached": bool(state.get("step_limit_reached")), "verified_actions": verified_actions(ctx.run_id)}
        schema_key = ctx.input.get("output_schema")
        if schema_key in OUTPUT_SCHEMAS:
            schema = OUTPUT_SCHEMAS[schema_key]
            parsed = structured_call(
                ctx,
                schema,
                [*state["messages"], HumanMessage(f"Now return your conclusion as a {schema.__name__} object.")],
                f"structured:{schema_key}",
            )
            output["structured"] = parsed.model_dump(mode="json")
        return {"final": output}

    g.add_node("finalize", finalize)
    g.add_edge(START, "agent")
    g.add_conditional_edges("agent", route_after_agent, {"tools": "tools", "done": "finalize"})
    g.add_edge("tools", "agent")
    g.add_edge("finalize", END)
    return g.compile(checkpointer=checkpointer)


def initial_state(ctx: RunContext) -> dict:
    return {"messages": initial_messages(ctx), "iterations": 0, "data": {}}
