"""Minimal tools agent, standing in for n8n's "AI Agent" (LangChain tool-calling agent)."""
from __future__ import annotations

import json
import logging
from dataclasses import dataclass, field
from typing import Callable

from .llm import ChatModel, ToolSpec
from .memory import WindowMemory

log = logging.getLogger(__name__)

MAX_ITERATIONS_MESSAGE = "Agent stopped due to max iterations."


@dataclass
class Tool:
    name: str
    description: str
    parameters: dict
    func: Callable[..., str]

    @property
    def spec(self) -> ToolSpec:
        return ToolSpec(self.name, self.description, self.parameters)


def single_input_tool(name: str, description: str, func: Callable[[str], str],
                      arg: str = "input", arg_description: str = "") -> Tool:
    schema = {"type": "object", "properties": {arg: {"type": "string"}}, "required": [arg]}
    if arg_description:
        schema["properties"][arg]["description"] = arg_description

    def call(**kwargs) -> str:
        value = kwargs.get(arg)
        if value is None and len(kwargs) == 1:  # tolerate a model that renames the argument
            value = next(iter(kwargs.values()))
        return func("" if value is None else str(value))

    return Tool(name, description, schema, call)


@dataclass
class AgentResult:
    output: str
    steps: list[dict] = field(default_factory=list)


def run_agent(
    model: ChatModel,
    system_message: str,
    user_input: str,
    tools: list[Tool],
    memory: WindowMemory | None = None,
    session_id: str | None = None,
    max_iterations: int = 10,
) -> AgentResult:
    by_name = {t.name: t for t in tools}
    messages: list[dict] = [{"role": "system", "content": system_message}]
    if memory is not None:
        messages.extend(memory.history(session_id))
    messages.append({"role": "user", "content": user_input})
    steps: list[dict] = []

    for _ in range(max_iterations):
        result = model.chat(messages, tools=[t.spec for t in tools] or None)
        if not result.tool_calls:
            output = result.content
            if memory is not None:
                memory.save(session_id, user_input, output)
            return AgentResult(output, steps)
        messages.append({"role": "assistant", "content": result.content, "tool_calls": result.tool_calls})
        for call in result.tool_calls:
            tool = by_name.get(call.name)
            if tool is None:
                observation = f"Error: tool {call.name!r} does not exist. Available tools: {', '.join(by_name)}"
            else:
                try:
                    observation = tool.func(**call.arguments)
                except TypeError as exc:
                    observation = f"Error: bad arguments for {call.name}: {exc}"
                except Exception as exc:  # tool errors go back to the model, as in n8n
                    log.exception("Tool %s failed", call.name)
                    observation = f"Error: {exc}"
            if not isinstance(observation, str):
                observation = json.dumps(observation, default=str)
            steps.append({"tool": call.name, "input": call.arguments, "output": observation})
            messages.append({"role": "tool", "tool_call_id": call.id, "name": call.name, "content": observation})

    if memory is not None:
        memory.save(session_id, user_input, MAX_ITERATIONS_MESSAGE)
    return AgentResult(MAX_ITERATIONS_MESSAGE, steps)
