"""Tool catalog.

Agents never call code directly: they request a tool by name, and the tools node looks it
up here, checks the agent is permitted to use it, validates the arguments against the
pydantic schema, evaluates approval policy for sensitive actions and only then executes it.
"""
from dataclasses import dataclass
from typing import Any, Callable, Optional

from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.agents.context import RunContext


@dataclass
class ToolSpec:
    name: str
    description: str
    args_model: type[BaseModel]
    func: Callable[[RunContext, Session, Any], dict]
    risk: str = "read"  # read | write | external
    category: str = "data"
    # Approval policy hook: action type + parameters evaluated against approval rules.
    action_type: Optional[str] = None
    policy_params: Optional[Callable[[RunContext, Session, Any], dict]] = None
    # (title, summary) shown in the Approval Center.
    describe: Optional[Callable[[RunContext, Session, Any], tuple[str, str]]] = None
    returns_untrusted: bool = False
    # Tools only some templates may use (e.g. delegation for orchestrator/operations).
    templates: Optional[tuple[str, ...]] = None

    def openai_schema(self) -> dict:
        schema = self.args_model.model_json_schema()
        schema.pop("title", None)
        return {"type": "function", "function": {"name": self.name, "description": self.description, "parameters": schema}}

    def public(self) -> dict:
        return {
            "name": self.name,
            "description": self.description,
            "risk": self.risk,
            "category": self.category,
            "action_type": self.action_type,
            "templates": list(self.templates) if self.templates else None,
            "parameters": self.args_model.model_json_schema(),
        }


TOOLS: dict[str, ToolSpec] = {}


def register(spec: ToolSpec) -> ToolSpec:
    TOOLS[spec.name] = spec
    return spec


def get_tools_for(names: list[str], template: str) -> list[ToolSpec]:
    out = []
    for n in names:
        spec = TOOLS.get(n)
        if spec and (spec.templates is None or template in spec.templates):
            out.append(spec)
    return out
