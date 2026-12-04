"""Router tests: deterministic rules, structured output parsing and LLM failure handling."""

from __future__ import annotations

import json

from app.agents.router import RouterAgent
from app.llm.client import LLMError, LLMResponse, NullLLM
from app.llm.fake import ScriptedLLM


def _plan(payload: dict) -> LLMResponse:
    return LLMResponse(text=json.dumps(payload))


def test_rules_route_settlement_to_support():
    decision = RouterAgent(NullLLM()).route("Quanto vou receber das vendas de ontem?")
    assert decision.plan == ["support"]
    assert decision.mode == "rules"


def test_rules_route_product_question_to_knowledge():
    decision = RouterAgent(NullLLM()).route("O que é o Pix na Getnet?")
    assert decision.plan == ["knowledge"]


def test_rules_route_human_request_to_escalation():
    decision = RouterAgent(NullLLM()).route("Quero falar com um atendente humano")
    assert decision.plan == ["escalation"]
    assert decision.language == "pt"


def test_rules_route_greeting_is_smalltalk():
    decision = RouterAgent(NullLLM()).route("Bom dia!")
    assert decision.intent == "smalltalk"


def test_llm_plan_is_parsed_and_deduplicated():
    llm = ScriptedLLM(
        [
            _plan(
                {
                    "intent": "support",
                    "plan": ["knowledge", "support", "support"],
                    "confidence": 0.8,
                    "language": "pt",
                    "rationale": "needs policy plus account data",
                }
            )
        ]
    )
    decision = RouterAgent(llm).route("Meu plano inclui antecipação?")
    assert decision.plan == ["knowledge", "support"]
    assert decision.confidence == 0.8
    assert decision.mode == "llm"


def test_invalid_plan_falls_back_to_rules():
    llm = ScriptedLLM(
        [_plan({"intent": "knowledge", "plan": ["nonsense"], "confidence": 0.9, "language": "pt", "rationale": ""})]
    )
    decision = RouterAgent(llm).route("Minha maquininha não conecta")
    assert decision.plan == ["support"]
    assert decision.mode == "rules"


def test_llm_error_falls_back_to_rules():
    llm = ScriptedLLM([LLMError("timeout")])
    decision = RouterAgent(llm).route("Qual a taxa do Pix?")
    assert decision.plan == ["knowledge"]
    assert decision.mode == "rules"


def test_json_fence_and_prose_are_tolerated():
    payload = '{"intent":"knowledge","plan":["knowledge"],"confidence":0.7,"language":"en","rationale":"x"}'
    text = f"Sure:\n```json\n{payload}\n```"
    decision = RouterAgent(ScriptedLLM([LLMResponse(text=text)])).route("What is Pix?")
    assert decision.plan == ["knowledge"]
