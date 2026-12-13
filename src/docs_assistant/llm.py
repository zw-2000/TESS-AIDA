"""Chat models with tool calling: Ollama (default) and Anthropic (optional).

Messages use one neutral shape so the agent loop does not care about the provider:

    {"role": "system" | "user", "content": str}
    {"role": "assistant", "content": str, "tool_calls": [ToolCall, ...]}
    {"role": "tool", "tool_call_id": str, "name": str, "content": str}
"""
from __future__ import annotations

import json
import uuid
from dataclasses import dataclass, field
from typing import Any, Protocol

from .config import ModelRole, Settings


@dataclass
class ToolCall:
    name: str
    arguments: dict
    id: str = field(default_factory=lambda: "call_" + uuid.uuid4().hex[:12])


@dataclass
class ToolSpec:
    name: str
    description: str
    parameters: dict  # JSON schema of the arguments


@dataclass
class ChatResult:
    content: str
    tool_calls: list[ToolCall] = field(default_factory=list)


class ChatModel(Protocol):
    # response_format: a JSON schema; the reply's content is then JSON text matching it.
    def chat(self, messages: list[dict], tools: list[ToolSpec] | None = None,
             response_format: dict | None = None) -> ChatResult: ...


# ---------------------------------------------------------------------------
class OllamaChat:
    def __init__(self, model: str, host: str | None = None, temperature: float | None = None,
                 num_ctx: int | None = None, client: Any = None, timeout: float | None = None) -> None:
        self.model = model
        self.options: dict[str, Any] = {}
        if temperature is not None:
            self.options["temperature"] = temperature
        if num_ctx is not None:
            self.options["num_ctx"] = num_ctx
        if client is None:
            import ollama

            client = ollama.Client(host=host, timeout=timeout)  # the library default is no timeout at all
        self.client = client

    @staticmethod
    def _to_ollama(messages: list[dict]) -> list[dict]:
        out = []
        for m in messages:
            if m["role"] == "assistant":
                msg: dict[str, Any] = {"role": "assistant", "content": m.get("content") or ""}
                if m.get("tool_calls"):
                    msg["tool_calls"] = [
                        {"function": {"name": tc.name, "arguments": tc.arguments}} for tc in m["tool_calls"]
                    ]
                out.append(msg)
            elif m["role"] == "tool":
                out.append({"role": "tool", "content": m["content"], "tool_name": m["name"]})
            else:
                out.append({"role": m["role"], "content": m["content"]})
        return out

    def chat(self, messages: list[dict], tools: list[ToolSpec] | None = None,
             response_format: dict | None = None) -> ChatResult:
        kwargs: dict[str, Any] = {"model": self.model, "messages": self._to_ollama(messages)}
        if response_format:
            kwargs["format"] = response_format
        if tools:
            kwargs["tools"] = [
                {"type": "function", "function": {"name": t.name, "description": t.description,
                                                   "parameters": t.parameters}}
                for t in tools
            ]
        if self.options:
            kwargs["options"] = self.options
        resp = self.client.chat(**kwargs)
        msg = resp["message"] if isinstance(resp, dict) else resp.message
        content = (msg["content"] if isinstance(msg, dict) else msg.content) or ""
        raw_calls = (msg.get("tool_calls") if isinstance(msg, dict) else msg.tool_calls) or []
        calls = []
        for tc in raw_calls:
            fn = tc["function"] if isinstance(tc, dict) else tc.function
            name = fn["name"] if isinstance(fn, dict) else fn.name
            args = fn["arguments"] if isinstance(fn, dict) else fn.arguments
            calls.append(ToolCall(name=name, arguments=dict(args or {})))
        return ChatResult(content=content, tool_calls=calls)


# ---------------------------------------------------------------------------
_REPLY_TOOL = "reply"


class AnthropicChat:
    def __init__(self, model: str, api_key: str | None = None, max_tokens: int = 4096,
                 temperature: float | None = None, client: Any = None) -> None:
        self.model = model
        self.max_tokens = max_tokens
        self.temperature = temperature
        if client is None:
            import anthropic

            client = anthropic.Anthropic(api_key=api_key) if api_key else anthropic.Anthropic()
        self.client = client

    @staticmethod
    def _to_anthropic(messages: list[dict]) -> tuple[str, list[dict]]:
        system_parts: list[str] = []
        out: list[dict] = []

        def push(role: str, blocks: list[dict]) -> None:
            if out and out[-1]["role"] == role:
                out[-1]["content"].extend(blocks)
            else:
                out.append({"role": role, "content": list(blocks)})

        for m in messages:
            role = m["role"]
            if role == "system":
                system_parts.append(m["content"])
            elif role == "user":
                push("user", [{"type": "text", "text": m["content"]}])
            elif role == "assistant":
                blocks: list[dict] = []
                if m.get("content"):
                    blocks.append({"type": "text", "text": m["content"]})
                for tc in m.get("tool_calls") or []:
                    blocks.append({"type": "tool_use", "id": tc.id, "name": tc.name, "input": tc.arguments})
                if blocks:
                    push("assistant", blocks)
            elif role == "tool":
                push("user", [{"type": "tool_result", "tool_use_id": m["tool_call_id"], "content": m["content"]}])
        return "\n\n".join(system_parts), out

    def chat(self, messages: list[dict], tools: list[ToolSpec] | None = None,
             response_format: dict | None = None) -> ChatResult:
        system, msgs = self._to_anthropic(messages)
        kwargs: dict[str, Any] = {"model": self.model, "max_tokens": self.max_tokens, "messages": msgs}
        if system:
            kwargs["system"] = system
        if self.temperature is not None:
            kwargs["temperature"] = self.temperature
        if response_format:  # structured output = one tool the model is forced to call
            tools = [ToolSpec(_REPLY_TOOL, "Give your reply.", response_format)]
            kwargs["tool_choice"] = {"type": "tool", "name": _REPLY_TOOL}
        if tools:
            kwargs["tools"] = [{"name": t.name, "description": t.description, "input_schema": t.parameters}
                               for t in tools]
        resp = self.client.messages.create(**kwargs)
        text, calls = [], []
        for block in resp.content:
            btype = getattr(block, "type", None)
            if btype == "text":
                text.append(block.text)
            elif btype == "tool_use" and response_format:
                return ChatResult(content=json.dumps(block.input))  # the forced tool's input is the whole reply
            elif btype == "tool_use":
                calls.append(ToolCall(name=block.name, arguments=dict(block.input or {}), id=block.id))
        return ChatResult(content="".join(text), tool_calls=calls)


# ---------------------------------------------------------------------------
def make_chat_model(role: ModelRole, settings: Settings) -> ChatModel:
    if role.provider == "ollama":
        return OllamaChat(role.model, host=settings.ollama_host, temperature=role.temperature,
                          num_ctx=role.num_ctx, timeout=settings.ollama_timeout)
    if role.provider == "anthropic":
        return AnthropicChat(role.model, api_key=settings.anthropic_api_key,
                             max_tokens=settings.anthropic_max_tokens, temperature=role.temperature)
    raise ValueError(f"Unknown model provider: {role.provider!r} (use 'ollama' or 'anthropic')")


def complete(model: ChatModel, prompt: str) -> str:
    """Single-prompt completion, like n8n's Basic LLM Chain."""
    return model.chat([{"role": "user", "content": prompt}]).content
