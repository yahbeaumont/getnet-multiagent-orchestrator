"""LLM gateway.

A thin OpenAI-compatible client with two rules that matter for agent reliability:
every call is bounded (timeout + retries) and every structured call is validated by the
caller. The `extractive` mode is a deliberate no-LLM fallback so the service still works
without credentials.
"""

from __future__ import annotations

import contextvars
import json
import logging
from dataclasses import dataclass, field
from typing import Any, Protocol

from openai import APIError, APITimeoutError, OpenAI

from app.core.config import Settings

logger = logging.getLogger(__name__)


@dataclass
class ToolCall:
    id: str
    name: str
    arguments: dict[str, Any]


@dataclass
class Usage:
    prompt_tokens: int = 0
    completion_tokens: int = 0

    def __add__(self, other: Usage) -> Usage:
        return Usage(self.prompt_tokens + other.prompt_tokens, self.completion_tokens + other.completion_tokens)


@dataclass
class LLMResponse:
    text: str = ""
    tool_calls: list[ToolCall] = field(default_factory=list)
    usage: Usage = field(default_factory=Usage)
    model: str = ""


class LLMError(RuntimeError):
    """Raised when the model cannot produce a usable answer after retries."""


class LLM(Protocol):
    mode: str
    model: str

    def chat(
        self,
        messages: list[dict[str, Any]],
        *,
        tools: list[dict[str, Any]] | None = None,
        response_schema: dict[str, Any] | None = None,
        temperature: float = 0.2,
        max_tokens: int | None = None,
    ) -> LLMResponse: ...


def _uses_max_completion_tokens(model: str) -> bool:
    return model.startswith(("gpt-5", "gpt-6", "o1", "o3", "o4"))


class OpenAIChatClient:
    """OpenAI-compatible chat client used in production and in the live demo."""

    mode = "llm"

    def __init__(self, settings: Settings) -> None:
        self.model = settings.llm_model
        self._max_tokens = settings.llm_max_output_tokens
        self._reasoning_effort = settings.llm_reasoning_effort
        self._client = OpenAI(
            api_key=settings.llm_api_key,
            base_url=settings.llm_base_url or None,
            timeout=settings.llm_timeout_s,
            max_retries=settings.llm_max_retries,
        )

    def chat(
        self,
        messages: list[dict[str, Any]],
        *,
        tools: list[dict[str, Any]] | None = None,
        response_schema: dict[str, Any] | None = None,
        temperature: float = 0.2,
        max_tokens: int | None = None,
    ) -> LLMResponse:
        kwargs: dict[str, Any] = {
            "model": self.model,
            "messages": messages,
            "temperature": temperature,
        }
        if _uses_max_completion_tokens(self.model):
            kwargs["max_completion_tokens"] = max_tokens or self._max_tokens
            if self._reasoning_effort:
                kwargs["reasoning_effort"] = self._reasoning_effort
        else:
            kwargs["max_tokens"] = max_tokens or self._max_tokens
        if tools:
            kwargs["tools"] = tools
            kwargs["tool_choice"] = "auto"
        if response_schema:
            kwargs["response_format"] = {
                "type": "json_schema",
                "json_schema": {"name": "payload", "strict": True, "schema": response_schema},
            }

        try:
            completion = self._client.chat.completions.create(**kwargs)
        except (APITimeoutError, APIError) as exc:
            logger.warning("llm call failed", extra={"context": {"model": self.model, "error": str(exc)}})
            raise LLMError(str(exc)) from exc

        if not completion.choices:
            raise LLMError("empty completion")
        message = completion.choices[0].message
        usage = completion.usage
        calls: list[ToolCall] = []
        for call in message.tool_calls or []:
            try:
                arguments = json.loads(call.function.arguments or "{}")
            except json.JSONDecodeError:
                arguments = {}
            calls.append(ToolCall(id=call.id, name=call.function.name, arguments=arguments))

        return LLMResponse(
            text=message.content or "",
            tool_calls=calls,
            usage=Usage(
                prompt_tokens=getattr(usage, "prompt_tokens", 0) or 0,
                completion_tokens=getattr(usage, "completion_tokens", 0) or 0,
            ),
            model=self.model,
        )


class NullLLM:
    """Used when LLM_PROVIDER=none: agents take their deterministic paths."""

    mode = "extractive"
    model = "extractive"

    def chat(self, *args: Any, **kwargs: Any) -> LLMResponse:  # pragma: no cover - defensive
        raise LLMError("LLM is disabled (LLM_PROVIDER=none)")


def build_llm(settings: Settings) -> LLM:
    if settings.llm_enabled:
        return OpenAIChatClient(settings)
    return NullLLM()


class UsageMeter:
    """Accumulates token usage for one request (context-local, concurrency-safe)."""

    def __init__(self) -> None:
        self.prompt_tokens = 0
        self.completion_tokens = 0
        self.calls = 0

    def add(self, usage: Usage) -> None:
        self.prompt_tokens += usage.prompt_tokens
        self.completion_tokens += usage.completion_tokens
        self.calls += 1


CURRENT_USAGE: contextvars.ContextVar[UsageMeter | None] = contextvars.ContextVar("llm_usage", default=None)


class MeteredLLM:
    """Wraps any LLM and records usage into the active request meter."""

    def __init__(self, inner: LLM) -> None:
        self._inner = inner
        self.mode = inner.mode
        self.model = inner.model

    def chat(self, messages: list[dict[str, Any]], **kwargs: Any) -> LLMResponse:
        response = self._inner.chat(messages, **kwargs)
        meter = CURRENT_USAGE.get()
        if meter is not None:
            meter.add(response.usage)
        return response
