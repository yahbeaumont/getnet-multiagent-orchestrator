"""Escalation Agent: creates one ticket, builds the operator summary and the merchant reply."""

from __future__ import annotations

import logging
import time

from app.agents.base import AgentContext, AgentResult, Handoff, ToolCallRecord
from app.llm.client import LLM, LLMError
from app.prompts import load_prompt
from app.tools.customer import CustomerTools

logger = logging.getLogger(__name__)

CATEGORY_BY_REASON = {
    "explicit_request": "other",
    "sensitive": "account",
    "customer_not_found": "account",
    "settlement": "settlement",
    "device": "device",
    "low_confidence": "other",
    "abstained": "product",
}
CATEGORY_QUEUE = {
    "settlement": "financeiro-recebiveis",
    "device": "hardware-pos",
    "account": "cadastro-conta",
    "product": "produtos",
    "other": "atendimento-geral",
}


class EscalationAgent:
    name = "escalation"

    def __init__(self, tools: CustomerTools, llm: LLM) -> None:
        self._tools = tools
        self._llm = llm

    def run(self, ctx: AgentContext, reason: str, summary: str = "") -> AgentResult:
        category = CATEGORY_BY_REASON.get(reason, "other")
        priority = "high" if reason in {"sensitive"} or "chargeback" in ctx.message.lower() else "normal"
        started = time.perf_counter()

        existing = self._tools.recent_ticket(ctx.user_id, category)
        if existing:
            ticket = existing
            ticket.setdefault("queue", CATEGORY_QUEUE.get(category, "atendimento-geral"))
            status = "skipped"
        else:
            result = self._tools.create_support_ticket(
                user_id=ctx.user_id,
                subject=ctx.message[:120],
                category=category,
                priority=priority,
                summary=summary or f"Escalation reason: {reason}. Message: {ctx.message[:400]}",
            )
            ticket = result.data
            status = "ok" if result.ok else "error"

        record = ToolCallRecord(
            tool="create_support_ticket",
            status=status,
            latency_ms=int((time.perf_counter() - started) * 1000),
            summary=f"ticket {ticket.get('ticket_id', 'n/a')} queue {ticket.get('queue', 'n/a')}",
            arguments={"category": category, "priority": priority},
            error=None if status != "error" else "ticket_creation_failed",
        )
        sla = f"{ticket.get('sla_hours', 24)}h"
        handoff = Handoff(
            required=True,
            ticket_id=ticket.get("ticket_id"),
            queue=ticket.get("queue"),
            sla=sla,
            summary=summary or ctx.message[:400],
            reason=reason,
        )
        answer = self._reply(ctx, handoff)
        return AgentResult(
            agent=self.name,
            answer=answer,
            confidence=0.7,
            tool_calls=[record],
            handoff=handoff,
            notes={"reason": reason},
        )

    def _reply(self, ctx: AgentContext, handoff: Handoff) -> str:
        if self._llm.mode == "llm":
            user = (
                f"Language: {ctx.language}\nMerchant message: {ctx.message}\n"
                f"Escalation reason: {handoff.reason}\nTicket: {handoff.ticket_id}\n"
                f"Queue: {handoff.queue}\nSLA: {handoff.sla}\n"
                f"Context summary: {handoff.summary}\n\nWrite the merchant reply."
            )
            try:
                response = self._llm.chat(
                    [
                        {"role": "system", "content": load_prompt("escalation")},
                        {"role": "user", "content": user},
                    ],
                    temperature=0.2,
                    max_tokens=300,
                )
                if response.text.strip():
                    return response.text.strip()
            except LLMError as exc:
                logger.warning("escalation reply failed", extra={"context": {"error": str(exc)}})
        if ctx.language == "pt":
            return (
                f"Abri o chamado {handoff.ticket_id} para o time {handoff.queue}, com prazo de "
                f"primeiro retorno em até {handoff.sla}. O atendimento funciona de segunda a "
                f"sábado, das 6h às 22h. Você pode acompanhar pelo Portal Minha Conta ou pelo "
                f"telefone 4002-4000."
            )
        return (
            f"I opened ticket {handoff.ticket_id} for the {handoff.queue} team, with a first "
            f"response within {handoff.sla}. Support runs Monday to Saturday, 6am–10pm (BRT). "
            f"You can follow it in the Minha Conta portal or call 4002-4000."
        )
