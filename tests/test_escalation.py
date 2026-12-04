"""Escalation Agent tests: ticket creation, idempotency, queue routing and SLA."""

from __future__ import annotations

from datetime import date

from app.agents.base import AgentContext
from app.agents.escalation import EscalationAgent
from app.llm.client import NullLLM
from app.tools.customer import CustomerTools

TODAY = date(2026, 12, 4)


def _ctx(message: str = "Quero falar com um humano") -> AgentContext:
    return AgentContext(request_id="r1", conversation_id="c1", user_id="cliente1988", message=message)


def _agent(conn) -> EscalationAgent:
    return EscalationAgent(CustomerTools(conn, today=TODAY), NullLLM())


def test_creates_ticket_with_handoff_details(conn):
    result = _agent(conn).run(_ctx(), reason="explicit_request")
    assert result.handoff is not None
    assert result.handoff.ticket_id.startswith("GN-2026-")
    assert result.handoff.queue == "atendimento-geral"
    assert result.handoff.sla == "24h"
    assert result.tool_calls[0].status == "ok"


def test_ticket_is_idempotent_within_window(conn):
    agent = _agent(conn)
    first = agent.run(_ctx(), reason="explicit_request")
    second = agent.run(_ctx(), reason="explicit_request")
    assert first.handoff.ticket_id == second.handoff.ticket_id
    assert second.tool_calls[0].status == "skipped"


def test_sensitive_gets_high_priority_and_short_sla(conn):
    result = _agent(conn).run(_ctx("Disputa de chargeback"), reason="sensitive")
    assert result.handoff.sla == "4h"
    assert result.handoff.queue == "cadastro-conta"


def test_device_reason_routes_to_hardware_queue(conn):
    result = _agent(conn).run(_ctx("Terminal sem contato há 3 dias"), reason="device")
    assert result.handoff.queue == "hardware-pos"


def test_reply_mentions_ticket_and_sla(conn):
    result = _agent(conn).run(_ctx(), reason="explicit_request")
    assert result.handoff.ticket_id in result.answer
    assert "24h" in result.answer
