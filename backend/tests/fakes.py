"""Test doubles for the LLM layer (used only by the test-suite).

ScriptedChatModel replays a queue of responses: AIMessages (optionally with tool calls)
for tool-loop steps, and pydantic objects for structured-output calls.
"""
import hashlib
import math
import re
import uuid
from typing import Any

from langchain_core.language_models import BaseChatModel
from langchain_core.messages import AIMessage
from langchain_core.outputs import ChatGeneration, ChatResult
from langchain_core.runnables import RunnableLambda
from pydantic import BaseModel


class Script:
    def __init__(self):
        self.queue: list[Any] = []
        self.calls: list[list] = []

    def push(self, *items):
        self.queue.extend(items)

    def pop(self):
        if not self.queue:
            raise AssertionError("ScriptedChatModel ran out of scripted responses")
        return self.queue.pop(0)


def tool_call(name: str, args: dict, content: str = "") -> AIMessage:
    return AIMessage(content=content, tool_calls=[{"name": name, "args": args, "id": f"call_{uuid.uuid4().hex[:8]}", "type": "tool_call"}], usage_metadata={"input_tokens": 10, "output_tokens": 5, "total_tokens": 15})


def answer(text: str) -> AIMessage:
    return AIMessage(content=text, usage_metadata={"input_tokens": 10, "output_tokens": 5, "total_tokens": 15})


class ScriptedChatModel(BaseChatModel):
    script: Any

    @property
    def _llm_type(self) -> str:
        return "scripted"

    def _generate(self, messages, stop=None, run_manager=None, **kwargs) -> ChatResult:
        self.script.calls.append(messages)
        item = self.script.pop()
        if isinstance(item, Exception):
            raise item
        assert isinstance(item, AIMessage), f"expected AIMessage in script, got {type(item)}"
        return ChatResult(generations=[ChatGeneration(message=item)])

    def bind_tools(self, tools, **kwargs):
        return self

    def with_structured_output(self, schema, *, method=None, include_raw=False, **kwargs):
        def _run(messages):
            self.script.calls.append(messages)
            item = self.script.pop()
            if isinstance(item, dict):
                item = schema.model_validate(item)
            assert isinstance(item, BaseModel), f"expected pydantic object in script, got {type(item)}"
            raw = AIMessage(content="", usage_metadata={"input_tokens": 20, "output_tokens": 10, "total_tokens": 30})
            return {"raw": raw, "parsed": item, "parsing_error": None} if include_raw else item

        return RunnableLambda(_run)


def fake_embed(texts: list[str]) -> list[list[float]]:
    """Deterministic bag-of-words hashing embedding (64 dims, L2-normalised)."""
    out = []
    for t in texts:
        vec = [0.0] * 64
        for tok in re.findall(r"[a-z0-9]+", t.lower()):
            vec[int(hashlib.md5(tok.encode()).hexdigest(), 16) % 64] += 1.0
        norm = math.sqrt(sum(v * v for v in vec)) or 1.0
        out.append([v / norm for v in vec])
    return out
