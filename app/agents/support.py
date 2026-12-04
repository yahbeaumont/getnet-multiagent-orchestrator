"""Customer Support Agent.

With an LLM it runs a bounded tool-calling loop (max `MAX_TOOL_STEPS`). Without one it
uses a deterministic planner that maps the question to the same tools, and composes the
answer from templates. Both paths produce the same `AgentResult`, so the API contract and
the tests do not depend on the model being available.
"""

from __future__ import annotations

import json
import logging
import re
import time
from typing import Any

from app.agents.base import AgentContext, AgentResult, ToolCallRecord
from app.core.config import Settings
from app.core.text import normalize
from app.llm.client import LLM, LLMError, ToolCall
from app.prompts import load_prompt
from app.tools.customer import CustomerTools

logger = logging.getLogger(__name__)

SETTLEMENT_CUES = (
    "settlement",
    "deposit",
    "deposited",
    "paid",
    "payout",
    "receivable",
    "recebimento",
    "receber",
    "depósito",
    "deposito",
    "cai",
    "vendas de ontem",
    "yesterday",
    "repasse",
)
DEVICE_CUES = (
    "machine",
    "terminal",
    "maquininha",
    "máquina",
    "connect",
    "internet",
    "wifi",
    "wi-fi",
    "error",
    "erro",
    "decline",
    "declined",
    "negada",
    "not working",
    "não funciona",
)
PROFILE_CUES = ("plan", "plano", "account", "conta", "bank", "banco", "domicílio", "domicilio")
ADQ_CODE_RE = re.compile(r"\b(?:adq\s*)?(\d-\d{2,3})\b", re.IGNORECASE)


class SupportAgent:
    name = "support"

    def __init__(self, tools: CustomerTools, llm: LLM, settings: Settings) -> None:
        self._tools = tools
        self._llm = llm
        self._settings = settings

    def run(self, ctx: AgentContext) -> AgentResult:
        if self._llm.mode == "llm":
            try:
                return self._llm_loop(ctx)
            except LLMError as exc:
                logger.warning("support llm failed; deterministic fallback", extra={"context": {"error": str(exc)}})
        return self._deterministic(ctx)

    # ------------------------------------------------------------- LLM loop
    def _llm_loop(self, ctx: AgentContext) -> AgentResult:
        messages: list[dict[str, Any]] = [
            {"role": "system", "content": load_prompt("support")},
            {
                "role": "user",
                "content": f"Merchant language: {ctx.language}\nMessage:\n<<<\n{ctx.message}\n>>>",
            },
        ]
        records: list[ToolCallRecord] = []
        missing_customer = False
        final_text = ""
        for _ in range(self._settings.max_tool_steps):
            response = self._llm.chat(
                messages,
                tools=self._tools.specs(),
                temperature=0,
                max_tokens=600,
            )
            if not response.tool_calls:
                final_text = response.text.strip()
                break
            messages.append(
                {
                    "role": "assistant",
                    "content": response.text or None,
                    "tool_calls": [
                        {
                            "id": call.id,
                            "type": "function",
                            "function": {"name": call.name, "arguments": json.dumps(call.arguments)},
                        }
                        for call in response.tool_calls
                    ],
                }
            )
            for call in response.tool_calls:
                record, result = self._execute(ctx, call)
                records.append(record)
                missing_customer = missing_customer or result.error == "customer_not_found"
                messages.append(
                    {
                        "role": "tool",
                        "tool_call_id": call.id,
                        "name": call.name,
                        "content": json.dumps(result.data if result.ok else {"error": result.error}),
                    }
                )

        if missing_customer:
            return AgentResult(
                agent=self.name,
                confidence=0.1,
                tool_calls=records,
                abstained=True,
                notes={"reason": "customer_not_found"},
            )
        if not final_text:
            final_text = self._compose(ctx, records)
        confidence = 0.9 if records else 0.6
        unsupported = _unsupported_amounts(final_text, ctx.scratch.get("tool_data", {}))
        if unsupported:
            # A wrong digit in a payout answer is worse than a less conversational one: when the
            # model quotes an amount that is not in the tool output (or a simple sum of it), the
            # deterministic composer takes over with the exact values.
            logger.warning(
                "support answer quoted unsupported amounts; using deterministic composer",
                extra={"context": {"amounts": unsupported[:5]}},
            )
            final_text = self._compose(ctx, records)
            confidence = min(confidence, 0.85)
            notes_mode = "llm_guarded"
        else:
            notes_mode = "llm"
        return AgentResult(
            agent=self.name,
            answer=final_text,
            confidence=confidence,
            tool_calls=records,
            notes={
                "mode": notes_mode,
                "escalation_reason": self._escalation_reason(ctx),
                "unsupported_amounts": unsupported,
            },
        )

    def _execute(self, ctx: AgentContext, call: ToolCall) -> tuple[ToolCallRecord, Any]:
        started = time.perf_counter()
        result = self._tools.run(call.name, call.arguments, user_id=ctx.user_id)
        record = ToolCallRecord(
            tool=call.name,
            status="ok" if result.ok else "error",
            latency_ms=int((time.perf_counter() - started) * 1000),
            summary=result.summary,
            arguments=call.arguments,
            error=result.error,
        )
        ctx.scratch.setdefault("tool_data", {})[call.name] = result.data if result.ok else {"error": result.error}
        return record, result

    # ------------------------------------------------------- deterministic
    def _deterministic(self, ctx: AgentContext) -> AgentResult:
        text = normalize(ctx.message)
        records: list[ToolCallRecord] = []
        plan: list[tuple[str, dict[str, Any]]] = []
        if any(cue in text for cue in DEVICE_CUES):
            arguments: dict[str, Any] = {"symptom": ctx.message[:120]}
            code = ADQ_CODE_RE.search(ctx.message)
            if code:
                arguments["error_code"] = code.group(1)
            terminal = re.search(r"\bT-\d{4}\b", ctx.message)
            if terminal:
                arguments["terminal_id"] = terminal.group(0)
            plan.append(("run_device_diagnostic", arguments))
        if any(cue in text for cue in SETTLEMENT_CUES):
            period = "last_7_days" if "7" in text or "week" in text or "semana" in text else "yesterday"
            plan.append(("get_sales_and_settlements", {"period": period}))
        if not plan or any(cue in text for cue in PROFILE_CUES):
            plan.append(("get_customer_profile", {}))

        for name, arguments in plan[: self._settings.max_tool_steps]:
            call = ToolCall(id=f"det_{name}", name=name, arguments=arguments)
            record, _ = self._execute(ctx, call)
            records.append(record)

        if any(record.error == "customer_not_found" for record in records):
            return AgentResult(
                agent=self.name,
                confidence=0.1,
                tool_calls=records,
                abstained=True,
                notes={"reason": "customer_not_found", "mode": "deterministic"},
            )
        answer = self._compose(ctx, records)
        escalation_reason = self._escalation_reason(ctx)
        return AgentResult(
            agent=self.name,
            answer=answer,
            confidence=0.85 if answer else 0.3,
            tool_calls=records,
            notes={"mode": "deterministic", "escalation_reason": escalation_reason},
        )

    @staticmethod
    def _escalation_reason(ctx: AgentContext) -> str | None:
        diagnostic = ctx.scratch.get("tool_data", {}).get("run_device_diagnostic") or {}
        return "device" if diagnostic.get("requires_escalation") else None

    # -------------------------------------------------------------- compose
    def _compose(self, ctx: AgentContext, records: list[ToolCallRecord]) -> str:
        data = ctx.scratch.get("tool_data", {})
        parts: list[str] = []
        sales = data.get("get_sales_and_settlements")
        if sales:
            parts.append(self._sales_text(ctx, sales))
        diagnostic = data.get("run_device_diagnostic")
        if diagnostic:
            parts.append(self._diagnostic_text(ctx, diagnostic))
        profile = data.get("get_customer_profile")
        if profile and not sales and not diagnostic:
            parts.append(self._profile_text(ctx, profile))
        if not parts:
            return (
                "Não consegui concluir a consulta agora. Posso abrir um chamado para o time de atendimento."
                if ctx.language == "pt"
                else "I could not complete the lookup. I can open a ticket for the support team."
            )
        return "\n\n".join(parts)

    def _sales_text(self, ctx: AgentContext, sales: dict[str, Any]) -> str:
        period = {"yesterday": "ontem", "today": "hoje", "last_7_days": "nos últimos 7 dias"}.get(
            sales["period"], sales["period"]
        )
        lines: list[str] = []
        delayed = sales.get("delayed", [])
        pending_tx = [tx for tx in sales.get("transactions", []) if tx.get("settlement_status") == "pending"]
        if ctx.language == "pt":
            lines.append(
                f"Vendas de {period}: {sales['transaction_count']} transação(ões), "
                f"total de {sales['total']}. Valor ainda a receber: {sales['pending_settlement']}."
            )
            for tx in pending_tx[:3]:
                lines.append(
                    f"- {_method_pt(tx['method'])} de {_money(tx['amount_cents'])} "
                    f"(NSU {tx['nsu']}) com previsão de depósito em {_fmt_date(tx['settlement_date'])}."
                )
            for item in delayed[:2]:
                lines.append(
                    f"- Atenção: {item['amount']} (NSU {item['nsu']}) está retido — {item['reason']}. "
                    f"Nova previsão: {_fmt_date(item['expected_settlement'])}."
                )
            lines.append(
                "Regra geral da Getnet: débito cai em 1 dia útil e crédito em 2 dias úteis, somente em dias úteis."
            )
        else:
            lines.append(
                f"Sales {period}: {sales['transaction_count']} transaction(s), total {sales['total']}. "
                f"Still to settle: {sales['pending_settlement']}."
            )
            for tx in pending_tx[:3]:
                lines.append(
                    f"- {tx['method'].capitalize()} of {_money(tx['amount_cents'])} "
                    f"(NSU {tx['nsu']}) expected to settle on {_fmt_date(tx['settlement_date'])}."
                )
            for item in delayed[:2]:
                lines.append(
                    f"- Heads-up: {item['amount']} (NSU {item['nsu']}) is on hold — {item['reason']}. "
                    f"New estimate: {_fmt_date(item['expected_settlement'])}."
                )
            lines.append(
                "Getnet's standard timing: debit settles in 1 business day, credit in 2 business "
                "days, and only on business days."
            )
        return "\n".join(lines)

    def _diagnostic_text(self, ctx: AgentContext, diag: dict[str, Any]) -> str:
        terminal = diag["terminal"]
        steps = diag.get("steps_pt", []) if ctx.language == "pt" else diag.get("steps", [])
        meaning = (diag.get("error_meaning_pt") if ctx.language == "pt" else diag.get("error_meaning")) or (
            "Falha de conexão" if ctx.language == "pt" else "Connectivity issue"
        )
        if ctx.language == "pt":
            head = (
                f"Terminal {terminal['terminal_id']} ({terminal['model']}, firmware "
                f"{terminal['firmware']}): {meaning.rstrip('.')}. Faça o teste nesta ordem:"
            )
        else:
            head = (
                f"Terminal {terminal['terminal_id']} ({terminal['model']}, firmware "
                f"{terminal['firmware']}): {meaning.rstrip('.')}. Please try these steps in order:"
            )
        numbered = "\n".join(f"{index + 1}. {step}" for index, step in enumerate(steps))
        tail = ""
        if diag.get("requires_escalation"):
            tail = (
                "\n\nO terminal está sem contato há mais de 48h. Recomendo abrir um chamado técnico."
                if ctx.language == "pt"
                else "\n\nThe terminal has not reported for more than 48h, so a technical ticket is recommended."
            )
        return f"{head}\n{numbered}{tail}"

    def _profile_text(self, ctx: AgentContext, profile: dict[str, Any]) -> str:
        terminals = ", ".join(f"{t['terminal_id']} ({t['model']})" for t in profile["terminals"])
        if ctx.language == "pt":
            return (
                f"Conta de {profile['name']} ({profile['segment']}), plano {profile['plan']}. "
                f"Terminais: {terminals}. Conta de recebimento: {profile['bank']['name']} "
                f"agência {profile['bank']['branch']}, conta {profile['bank']['account']}."
            )
        return (
            f"Account for {profile['name']} ({profile['segment']}), plan {profile['plan']}. "
            f"Terminals: {terminals}. Settlement account: {profile['bank']['name']} "
            f"branch {profile['bank']['branch']}, account {profile['bank']['account']}."
        )


def _money(cents: int) -> str:
    return f"R$ {cents / 100:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")


AMOUNT_RE = re.compile(r"R\$\s*(\d{1,3}(?:\.\d{3})+(?:,\d{2})?|\d+(?:,\d{2})?)")


def _parse_amount(raw: str) -> int | None:
    """Parse a Brazilian-formatted amount into cents ("1.240,00" -> 124000)."""
    cleaned = raw.replace(".", "").replace(",", ".")
    try:
        return round(float(cleaned) * 100)
    except ValueError:
        return None


def _collect_amounts(node: Any, acc: set[int]) -> None:
    if isinstance(node, dict):
        for key, value in node.items():
            if key == "amount_cents" and isinstance(value, int):
                acc.add(value)
            else:
                _collect_amounts(value, acc)
    elif isinstance(node, list):
        for item in node:
            _collect_amounts(item, acc)
    elif isinstance(node, str):
        for match in AMOUNT_RE.finditer(node):
            parsed = _parse_amount(match.group(1))
            if parsed is not None:
                acc.add(parsed)


def _supported_amounts(tool_data: dict[str, Any]) -> set[int]:
    amounts: set[int] = set()
    _collect_amounts(tool_data, amounts)
    # Merchants do the arithmetic in their head ("630,50 already released"), so simple sums of
    # two quoted amounts are accepted as grounded.
    values = sorted(amounts)
    sums = {a + b for i, a in enumerate(values) for b in values[i + 1 :] if a + b < 10**9}
    return amounts | sums


def _unsupported_amounts(text: str, tool_data: dict[str, Any]) -> list[str]:
    supported = _supported_amounts(tool_data)
    unsupported: list[str] = []
    for match in AMOUNT_RE.finditer(text or ""):
        parsed = _parse_amount(match.group(1))
        if parsed is None or parsed < 100:  # ignore "R$ 0,01" test sales
            continue
        if parsed not in supported and match.group(0) not in unsupported:
            unsupported.append(match.group(0))
    return unsupported


def _method_pt(method: str) -> str:
    return {"credit": "Crédito", "debit": "Débito", "pix": "Pix"}.get(method, method.capitalize())


def _fmt_date(value: str) -> str:
    year, month, day = value.split("-")
    return f"{day}/{month}/{year}"
