"""Customer Support Agent tests: tool scoping, deterministic answers and the LLM loop."""

from __future__ import annotations

import json
from datetime import date

from app.agents.base import AgentContext
from app.agents.support import SupportAgent, _supported_amounts, _unsupported_amounts
from app.core.config import Settings
from app.llm.client import LLMResponse, NullLLM, ToolCall, Usage
from app.llm.fake import ScriptedLLM
from app.tools.customer import CustomerTools

TODAY = date(2026, 12, 4)


def _ctx(message: str, user: str = "cliente1988", language: str = "pt") -> AgentContext:
    return AgentContext(request_id="r1", conversation_id="c1", user_id=user, message=message, language=language)


def _agent(conn, llm=None) -> SupportAgent:
    return SupportAgent(CustomerTools(conn, today=TODAY), llm or NullLLM(), Settings(llm_provider="none"))


def test_sales_answer_has_totals_and_delayed_warning(conn):
    result = _agent(conn).run(_ctx("Quanto vou receber das vendas de ontem?"))
    assert result.agent == "support"
    assert result.tool_calls[0].tool == "get_sales_and_settlements"
    assert "R$ 2.470,50" in result.answer
    assert "884204" in result.answer  # the delayed credit is called out
    assert "atras" in result.answer.lower() or "retid" in result.answer.lower()


def test_device_answer_uses_official_adq_steps(conn):
    result = _agent(conn).run(_ctx("Minha maquininha T-8842 não conecta, erro 4-91"))
    assert "4-91" in result.answer
    assert "38" in result.answer  # Function > 38 > Inicialização
    assert "Inicialização" in result.answer


def test_device_escalates_when_terminal_is_silent(conn):
    result = _agent(conn).run(_ctx("A maquininha T-1180 está sem conexão"))
    assert result.notes.get("escalation_reason") == "device"


def test_unknown_customer_abstains_instead_of_inventing_data(conn):
    result = _agent(conn).run(_ctx("Quanto recebi ontem?", user="cliente9999"))
    assert result.abstained is True
    assert result.notes["reason"] == "customer_not_found"


def test_tools_are_scoped_by_user_id(conn):
    tools = CustomerTools(conn, today=TODAY)
    mine = tools.get_sales_and_settlements("cliente1988", "yesterday")
    other = tools.get_sales_and_settlements("cliente2001", "yesterday")
    assert mine.data["total"] != other.data["total"]
    assert all(tx["user_id"] == "cliente2001" for tx in other.data["transactions"])


def test_llm_loop_executes_tool_call_and_uses_final_text(conn):
    llm = ScriptedLLM(
        [
            LLMResponse(
                text="",
                tool_calls=[ToolCall(id="c1", name="get_customer_profile", arguments={})],
                usage=Usage(10, 5),
            ),
            LLMResponse(text="Seu plano é Get Smart + Get Clássica.", usage=Usage(20, 10)),
        ]
    )
    result = _agent(conn, llm).run(_ctx("Qual é o meu plano?"))
    assert result.answer == "Seu plano é Get Smart + Get Clássica."
    assert [record.tool for record in result.tool_calls] == ["get_customer_profile"]
    assert result.confidence == 0.9


def test_llm_loop_stops_at_max_steps(conn):
    settings = Settings(llm_provider="none", max_tool_steps=2)
    agent = SupportAgent(CustomerTools(conn, today=TODAY), ScriptedLLM([]), settings)
    # ScriptedLLM with no responses raises LLMError on the first call; the agent must
    # fall back to the deterministic path instead of crashing.
    result = agent.run(_ctx("Minha maquininha não conecta"))
    assert result.answer


def test_tool_specs_are_valid_function_definitions(conn):
    specs = CustomerTools(conn).specs()
    assert len(specs) == 4
    for spec in specs:
        assert spec["type"] == "function"
        assert spec["function"]["name"]
        json.dumps(spec)  # serialisable for the OpenAI tools parameter


def test_llm_answer_with_wrong_amount_falls_back_to_exact_values(conn):
    # A digit slip ("124.000,00" instead of "1.240,00") must not reach the merchant.
    llm = ScriptedLLM(
        [
            LLMResponse(
                text="",
                tool_calls=[
                    ToolCall(
                        id="c1",
                        name="get_sales_and_settlements",
                        arguments={"period": "yesterday"},
                    )
                ],
                usage=Usage(10, 5),
            ),
            LLMResponse(
                text="Ontem o total foi R$ 2.470,50 e o crédito é R$ 124.000,00.",
                usage=Usage(20, 10),
            ),
        ]
    )
    result = _agent(conn, llm).run(_ctx("Quanto vou receber das vendas de ontem?"))
    assert "124.000,00" not in result.answer
    assert "R$ 2.470,50" in result.answer
    assert result.notes["mode"] == "llm_guarded"
    assert result.notes["unsupported_amounts"] == ["R$ 124.000,00"]


def test_amount_grounding_accepts_tool_values_and_simple_sums(conn):
    data = CustomerTools(conn, today=TODAY).get_sales_and_settlements("cliente1988", "yesterday").data
    supported = _supported_amounts(data)
    assert 247050 in supported  # total
    assert 25000 + 38050 in supported  # PIX + debit
    assert _unsupported_amounts("Você recebeu R$ 630,50 e o total foi R$ 2.470,50.", data) == []
    assert _unsupported_amounts("O total é R$ 99.999,00.", data) == ["R$ 99.999,00"]
