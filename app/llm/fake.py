"""Deterministic LLM doubles for tests and recordings.

`ScriptedLLM` returns queued responses in order. `RuleBasedLLM` is a tiny offline model
used by the demo recorder: it routes by keywords and writes short answers from the
provided evidence, so a full trace can be captured without any API key.
"""

from __future__ import annotations

import json
import re
from collections import deque
from collections.abc import Iterable
from typing import Any

from app.llm.client import LLMError, LLMResponse, ToolCall, Usage


class ScriptedLLM:
    mode = "llm"
    model = "scripted"

    def __init__(self, responses: Iterable[LLMResponse | Exception]) -> None:
        self._queue = deque(responses)
        self.calls: list[dict[str, Any]] = []

    def chat(self, messages: list[dict[str, Any]], **kwargs: Any) -> LLMResponse:
        self.calls.append({"messages": messages, **kwargs})
        if not self._queue:
            raise LLMError("scripted responses exhausted")
        item = self._queue.popleft()
        if isinstance(item, Exception):
            raise item
        return item


class RuleBasedLLM:
    """Offline stand-in that imitates the two LLM roles used by the agents."""

    mode = "llm"
    model = "rule-based"

    def __init__(self) -> None:
        self.calls = 0

    def chat(
        self,
        messages: list[dict[str, Any]],
        *,
        tools: list[dict[str, Any]] | None = None,
        response_schema: dict[str, Any] | None = None,
        **kwargs: Any,
    ) -> LLMResponse:
        self.calls += 1
        user = next((m["content"] for m in reversed(messages) if m["role"] == "user"), "")
        if isinstance(user, list):
            user = " ".join(part.get("text", "") for part in user if isinstance(part, dict))
        if response_schema is not None:
            return LLMResponse(text=json.dumps(self._plan(user)), usage=Usage(40, 20), model=self.model)
        if tools:
            return self._tool_turn(user, tools)
        return LLMResponse(text=self._answer(user), usage=Usage(200, 80), model=self.model)

    # --- router -----------------------------------------------------------
    @staticmethod
    def _plan(message: str) -> dict[str, Any]:
        text = message.lower()
        account = any(
            word in text for word in ("my sales", "minhas vendas", "settlement", "deposit", "receber", "recebimento")
        )
        device = any(word in text for word in ("machine", "maquininha", "connect", "error", "erro", "decline"))
        product = any(
            word in text
            for word in ("get ", "pix", "crediário", "crediario", "antecipação", "antecipacao", "link", "taxa")
        )
        if account or device:
            plan = ["support"]
            if product:
                plan.insert(0, "knowledge")
            return {
                "intent": "support",
                "plan": plan,
                "confidence": 0.82,
                "language": "pt" if re.search(r"[ãõçáéíóúâêô]", text) else "en",
                "rationale": "account or device keywords detected",
            }
        if any(word in text for word in ("human", "atendente", "operator")):
            return {
                "intent": "escalation",
                "plan": ["escalation"],
                "confidence": 0.8,
                "language": "pt" if "atendente" in text else "en",
                "rationale": "explicit human request",
            }
        return {
            "intent": "knowledge",
            "plan": ["knowledge"],
            "confidence": 0.7,
            "language": "pt" if re.search(r"[ãõçáéíóúâêô]", text) else "en",
            "rationale": "product question",
        }

    # --- support tool loop ------------------------------------------------
    @staticmethod
    def _tool_turn(message: str, tools: list[dict[str, Any]]) -> LLMResponse:
        text = message.lower()
        available = {tool["function"]["name"] for tool in tools}
        if any(word in text for word in ("connect", "wifi", "wi-fi", "internet", "error", "erro", "decline")):
            name = "run_device_diagnostic"
        else:
            name = "get_sales_and_settlements"
        if name not in available:
            return LLMResponse(text="", tool_calls=[])
        arguments: dict[str, Any] = {}
        if name == "get_sales_and_settlements":
            arguments = {"period": "yesterday"}
        if name == "run_device_diagnostic":
            code = re.search(r"\b(?:adq[-\s]?)?(\d{1,2}[-.]\d{2})\b", text)
            arguments = {"symptom": message[:120]}
            if code:
                arguments["error_code"] = code.group(1).replace(".", "-")
        return LLMResponse(
            text="",
            tool_calls=[ToolCall(id=f"call_{name}", name=name, arguments=arguments)],
            usage=Usage(120, 30),
            model="rule-based",
        )

    @staticmethod
    def _answer(message: str) -> str:
        return (
            "I can help with that. Based on the Getnet documentation retrieved for this "
            "question, the details are summarised below."
        )
