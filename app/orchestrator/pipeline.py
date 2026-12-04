"""Orchestrator: turns one merchant message into one auditable answer.

Execution order is fixed and visible in the trace: input guardrails → router → plan steps
→ escalation decision → output guardrails → metrics/log/trace.
"""

from __future__ import annotations

import logging
import time
import uuid
from dataclasses import dataclass, field
from typing import Any

from app.agents.base import AgentContext, AgentResult
from app.agents.escalation import EscalationAgent
from app.agents.knowledge import KnowledgeAgent
from app.agents.router import RouterAgent
from app.agents.support import SupportAgent
from app.core.config import Settings
from app.core.observability import Metrics, Trace, TraceStore
from app.core.security import user_hash
from app.guardrails.input import Flag, InputGuardrails
from app.guardrails.output import OutputGuardrails
from app.llm.client import CURRENT_USAGE, UsageMeter

logger = logging.getLogger(__name__)


@dataclass
class ChatResult:
    request_id: str
    conversation_id: str
    answer: str
    agent_path: list[str]
    confidence: float
    citations: list[dict[str, str]]
    tool_calls: list[dict[str, Any]]
    guardrails: dict[str, Any]
    handoff: dict[str, Any] | None
    usage: dict[str, Any]
    latency_ms: int
    trace_url: str
    route: str = ""
    mode: str = "extractive"
    flags: list[Flag] = field(default_factory=list)


class Orchestrator:
    def __init__(
        self,
        *,
        settings: Settings,
        router: RouterAgent,
        knowledge: KnowledgeAgent,
        support: SupportAgent,
        escalation: EscalationAgent,
        input_guard: InputGuardrails,
        output_guard: OutputGuardrails,
        metrics: Metrics,
        traces: TraceStore,
        llm_mode: str,
    ) -> None:
        self._settings = settings
        self._router = router
        self._knowledge = knowledge
        self._support = support
        self._escalation = escalation
        self._input = input_guard
        self._output = output_guard
        self._metrics = metrics
        self._traces = traces
        self._llm_mode = llm_mode

    @property
    def llm_mode(self) -> str:
        return self._llm_mode

    def handle(
        self, *, message: str, user_id: str, conversation_id: str | None = None, locale: str | None = None
    ) -> ChatResult:
        started = time.perf_counter()
        request_id = uuid.uuid4().hex[:16]
        conversation_id = conversation_id or request_id
        trace = Trace(request_id, conversation_id, user_hash(user_id))
        meter = UsageMeter()
        token = CURRENT_USAGE.set(meter)
        flags: list[Flag] = []
        try:
            with trace.step("input_guardrails"):
                verdict = self._input.check(message, user_id)
                flags = verdict.flags
            for flag in flags:
                self._metrics.guardrails.labels(flag.code, flag.severity).inc()

            if verdict.blocked:
                trace.add("blocked", reason=flags[-1].code if flags else "guardrail")
                return self._finish(
                    trace=trace,
                    started=started,
                    answer=verdict.reply,
                    route="blocked",
                    agent_path=["guardrails"],
                    confidence=0.0,
                    results=[],
                    flags=flags,
                    handoff=None,
                    meter=meter,
                    outcome="blocked",
                )

            with trace.step("router") as detail:
                decision = self._router.route(message, language_hint=locale.split("-")[0] if locale else None)
                detail.update(
                    intent=decision.intent,
                    plan=decision.plan,
                    confidence=decision.confidence,
                    mode=decision.mode,
                    rationale=decision.rationale,
                )

            ctx = AgentContext(
                request_id=request_id,
                conversation_id=conversation_id,
                user_id=user_id,
                message=message,
                language=decision.language,
                route=decision.intent,
                plan=decision.plan,
            )
            results: list[AgentResult] = []
            escalation_result: AgentResult | None = None
            abstained = False
            customer_missing = False
            support_escalation: str | None = None

            for agent_name in decision.plan:
                if agent_name == "knowledge":
                    with trace.step("knowledge_agent") as step_detail:
                        result = self._knowledge.run(ctx)
                        step_detail.update(
                            confidence=result.confidence,
                            abstained=result.abstained,
                            citations=len(result.citations),
                            notes=result.notes,
                        )
                        results.append(result)
                        abstained = abstained or result.abstained
                        self._metrics.agent_steps.labels("knowledge", "abstain" if result.abstained else "ok").inc()
                elif agent_name == "support":
                    with trace.step("support_agent") as step_detail:
                        result = self._support.run(ctx)
                        step_detail.update(
                            confidence=result.confidence,
                            abstained=result.abstained,
                            tools=[record.tool for record in result.tool_calls],
                            notes=result.notes,
                        )
                        results.append(result)
                        customer_missing = customer_missing or result.notes.get("reason") == "customer_not_found"
                        support_escalation = support_escalation or result.notes.get("escalation_reason")
                        self._metrics.agent_steps.labels("support", "abstain" if result.abstained else "ok").inc()
                        for record in result.tool_calls:
                            self._metrics.tool_calls.labels(record.tool, record.status).inc()
                elif agent_name == "escalation":
                    with trace.step("escalation_agent") as step_detail:
                        result = self._escalation.run(
                            ctx,
                            reason="explicit_request",
                            summary=f"Merchant asked for a human. Message: {message[:300]}",
                        )
                        step_detail.update(ticket=result.handoff.ticket_id if result.handoff else None)
                        escalation_result = result
                        results.append(result)
                        self._metrics.agent_steps.labels("escalation", "ok").inc()

            confidence = _combine_confidence(results)
            sensitive = any(flag.code == "sensitive_topic" for flag in flags)
            need_escalation = escalation_result is None and (
                customer_missing
                or (abstained and not _has_substantive_answer(results))
                or sensitive
                or support_escalation is not None
                or confidence < self._settings.router_confidence_threshold
            )
            if need_escalation:
                reason = (
                    "customer_not_found"
                    if customer_missing
                    else "sensitive"
                    if sensitive
                    else support_escalation
                    if support_escalation
                    else "abstained"
                )
                summary = _summary_for_operator(message, results, reason)
                with trace.step("escalation_agent") as step_detail:
                    escalation_result = self._escalation.run(ctx, reason=reason, summary=summary)
                    step_detail.update(
                        ticket=escalation_result.handoff.ticket_id if escalation_result.handoff else None,
                        reason=reason,
                    )
                    results.append(escalation_result)
                    self._metrics.agent_steps.labels("escalation", "ok").inc()
                    self._metrics.escalations.labels(reason).inc()

            answer = self._compose_answer(results, escalation_result, ctx.language)
            final_confidence = _combine_confidence(results)
            with trace.step("output_guardrails") as step_detail:
                output = self._output.check(
                    answer,
                    final_confidence,
                    already_escalated=escalation_result is not None,
                )
                step_detail.update(flags=output.flags, needs_escalation=output.needs_escalation)
                for item in output.flags:
                    self._metrics.guardrails.labels(item["code"], item["severity"]).inc()

            if output.needs_escalation and escalation_result is None:
                escalation_result = self._escalation.run(
                    ctx,
                    reason="low_confidence",
                    summary=_summary_for_operator(message, results, "low_confidence"),
                )
                results.append(escalation_result)
                answer = escalation_result.answer
                final_confidence = max(final_confidence, 0.6)

            handoff = escalation_result.handoff.to_dict() if escalation_result and escalation_result.handoff else None
            agent_path = [result.agent for result in results]
            return self._finish(
                trace=trace,
                started=started,
                answer=answer,
                route="+".join(decision.plan),
                agent_path=agent_path,
                confidence=round(final_confidence, 3),
                results=results,
                flags=flags + [Flag(item["code"], item["severity"], item["detail"]) for item in output.flags],
                handoff=handoff,
                meter=meter,
                outcome="escalated" if handoff else "answered",
            )
        finally:
            CURRENT_USAGE.reset(token)

    # ------------------------------------------------------------------ helpers
    def _compose_answer(self, results: list[AgentResult], escalation: AgentResult | None, language: str) -> str:
        others = [result.answer.strip() for result in results if result.agent != "escalation" and result.answer.strip()]
        if escalation is not None:
            reason = escalation.notes.get("reason")
            if reason in {"explicit_request", "sensitive"} or not others:
                # A pure handoff needs the ticket, not a half answer.
                return escalation.answer
            # Operational handoff (e.g. a device that needs a technician): keep the
            # actionable steps and append the ticket, so the merchant is not left waiting.
            return "\n\n".join([*others, escalation.answer])
        parts = others
        if not parts:
            return (
                "Não consegui responder com segurança. Vou encaminhar para o atendimento humano."
                if language == "pt"
                else "I could not answer safely. I will hand this to a human agent."
            )
        return "\n\n".join(parts)

    def _finish(
        self,
        *,
        trace: Trace,
        started: float,
        answer: str,
        route: str,
        agent_path: list[str],
        confidence: float,
        results: list[AgentResult],
        flags: list[Flag],
        handoff: dict[str, Any] | None,
        meter: UsageMeter,
        outcome: str,
    ) -> ChatResult:
        latency_ms = int((time.perf_counter() - started) * 1000)
        self._metrics.latency.observe(latency_ms / 1000)
        self._metrics.requests.labels(route, outcome).inc()
        if meter.calls:
            self._metrics.llm_calls.labels("model", "ok").inc(meter.calls)
            self._metrics.llm_tokens.labels("model", "prompt").inc(meter.prompt_tokens)
            self._metrics.llm_tokens.labels("model", "completion").inc(meter.completion_tokens)

        citations: list[dict[str, str]] = []
        tool_calls: list[dict[str, Any]] = []
        for result in results:
            for citation in result.citations:
                if citation.to_dict() not in citations:
                    citations.append(citation.to_dict())
            tool_calls.extend(record.to_dict() for record in result.tool_calls)

        trace.add(
            "response",
            route=route,
            agents=agent_path,
            confidence=confidence,
            outcome=outcome,
            latency_ms=latency_ms,
        )
        self._traces.put(trace)

        chat_result = ChatResult(
            request_id=trace.request_id,
            conversation_id=trace.conversation_id,
            answer=answer,
            agent_path=agent_path,
            confidence=confidence,
            citations=citations,
            tool_calls=tool_calls,
            guardrails={
                "blocked": outcome == "blocked",
                "flags": [flag.to_dict() for flag in flags],
            },
            handoff=handoff,
            usage={
                "prompt_tokens": meter.prompt_tokens,
                "completion_tokens": meter.completion_tokens,
                "llm_calls": meter.calls,
                "mode": self._llm_mode,
            },
            latency_ms=latency_ms,
            trace_url=f"/v1/traces/{trace.request_id}",
            route=route,
            mode=self._llm_mode,
        )
        logger.info(
            "chat handled",
            extra={
                "context": {
                    "request_id": trace.request_id,
                    "conversation_id": trace.conversation_id,
                    "user_hash": trace.user_hash,
                    "route": route,
                    "agents": agent_path,
                    "confidence": confidence,
                    "latency_ms": latency_ms,
                    "outcome": outcome,
                    "guardrails": [flag.code for flag in flags],
                    "tools": [call["tool"] for call in tool_calls],
                    "tokens": meter.prompt_tokens + meter.completion_tokens,
                }
            },
        )
        return chat_result


def _combine_confidence(results: list[AgentResult]) -> float:
    scored = [result.confidence for result in results if result.confidence > 0]
    if not scored:
        return 0.0
    return sum(scored) / len(scored)


def _has_substantive_answer(results: list[AgentResult]) -> bool:
    return any(len(result.answer.strip()) > 40 and not result.abstained for result in results)


def _summary_for_operator(message: str, results: list[AgentResult], reason: str) -> str:
    tools = [record.tool for result in results for record in result.tool_calls]
    return (
        f"Reason: {reason}. Question: {message[:300]}. "
        f"Agents: {', '.join(result.agent for result in results) or 'none'}. "
        f"Tools: {', '.join(tools) or 'none'}."
    )
