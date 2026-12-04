"""Customer Support tools backed by the seeded SQLite database.

Design rules:
- `user_id` is never a model argument; it comes from the authenticated request.
- Every query is parameterised and filtered by that `user_id`.
- Tool outputs are compact JSON plus a deterministic summary, so the same facts are
  available to the LLM and to the extractive fallback.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Callable
from datetime import date, datetime, timedelta
from typing import Any

from app.core.text import mask_account, mask_document
from app.tools.base import ToolResult, function_spec

ERROR_CODES: dict[str, dict[str, Any]] = {
    "1-50": {
        "meaning": "ADQ 1-50 — card read error.",
        "meaning_pt": "ADQ 1-50 — erro de leitura do cartão.",
        "steps": [
            "Press the Function key, type 38 and confirm (the screen turns green).",
            "Select 'Inicialização' and confirm again.",
            "Run a test sale with a known-good card.",
        ],
        "steps_pt": [
            "Pressione a tecla Função, digite 38 e confirme (a tela fica verde).",
            "Selecione 'Inicialização' e confirme novamente.",
            "Faça uma venda de teste com um cartão em bom estado.",
        ],
    },
    "4-83": {
        "meaning": "ADQ 4-83 — integration error with the card brands.",
        "meaning_pt": "ADQ 4-83 — erro de integração com as bandeiras.",
        "steps": [
            "Press the Function key, type 38 and confirm.",
            "Select 'Inicialização' and confirm.",
            "Run a test sale; if the code repeats, open a ticket with the NSU.",
        ],
        "steps_pt": [
            "Pressione a tecla Função, digite 38 e confirme.",
            "Selecione 'Inicialização' e confirme.",
            "Faça uma venda de teste; se o código repetir, abra um chamado informando o NSU.",
        ],
    },
    "4-91": {
        "meaning": "ADQ 4-91 — sale approval error.",
        "meaning_pt": "ADQ 4-91 — erro de aprovação da venda.",
        "steps": [
            "Press the Function key, type 38 and confirm.",
            "Select 'Inicialização' and confirm again.",
            "Run a test sale; if declined again, check the issuer's message on screen.",
        ],
        "steps_pt": [
            "Pressione a tecla Função, digite 38 e confirme.",
            "Selecione 'Inicialização' e confirme novamente.",
            "Faça uma venda de teste; se for negada de novo, veja a mensagem do emissor na tela.",
        ],
    },
}

CONNECTIVITY_STEPS = [
    "Open Settings > Wi-Fi on the terminal, reconnect to the network and re-enter the password.",
    "If Wi-Fi fails, disable Wi-Fi so the terminal uses the 4G chip, then run a test sale.",
    "Restart the terminal and wait for the network icon to turn solid.",
    "Check for a firmware update in Settings > Update and install it if available.",
    "Run a R$ 0,01 test sale to confirm the connection.",
]

CONNECTIVITY_STEPS_PT = [
    "Abra Configurações > Wi-Fi no terminal, reconecte à rede e digite a senha novamente.",
    "Se o Wi-Fi falhar, desligue o Wi-Fi para o terminal usar o chip 4G e faça uma venda de teste.",
    "Reinicie o terminal e aguarde o ícone de rede ficar fixo.",
    "Verifique se há atualização de firmware em Configurações > Atualização e instale.",
    "Faça uma venda de teste de R$ 0,01 para confirmar a conexão.",
]


def _money(cents: int) -> str:
    return f"R$ {cents / 100:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")


class CustomerTools:
    def __init__(self, conn: sqlite3.Connection, today: date | None = None) -> None:
        self._conn = conn
        self._today = today

    @property
    def today(self) -> date:
        return self._today or date.today()

    # ------------------------------------------------------------------ specs
    def specs(self) -> list[dict[str, Any]]:
        return [
            function_spec(
                "get_customer_profile",
                "Return the merchant profile: name, masked document, segment, plan, terminals and masked bank account.",
                {"type": "object", "properties": {}, "additionalProperties": False},
            ),
            function_spec(
                "get_sales_and_settlements",
                "Return the merchant's sales for a period with amounts, payment method, settlement date and status.",
                {
                    "type": "object",
                    "properties": {
                        "period": {
                            "type": "string",
                            "enum": ["today", "yesterday", "last_7_days"],
                            "description": "Period to aggregate.",
                        },
                        "method": {
                            "type": "string",
                            "enum": ["all", "credit", "debit", "pix"],
                            "description": "Optional payment method filter.",
                        },
                    },
                    "required": ["period"],
                    "additionalProperties": False,
                },
            ),
            function_spec(
                "run_device_diagnostic",
                "Diagnose a terminal problem: connectivity checks, firmware, last contact and known ADQ error codes.",
                {
                    "type": "object",
                    "properties": {
                        "terminal_id": {"type": "string", "description": "Terminal ID, e.g. T-8842."},
                        "error_code": {"type": "string", "description": "ADQ code shown on screen, e.g. 4-91."},
                        "symptom": {"type": "string", "description": "Short description of the symptom."},
                    },
                    "required": [],
                    "additionalProperties": False,
                },
            ),
            function_spec(
                "create_support_ticket",
                "Open a human support ticket with a summary and SLA. "
                "Use when the issue cannot be resolved by the other tools.",
                {
                    "type": "object",
                    "properties": {
                        "subject": {"type": "string"},
                        "category": {
                            "type": "string",
                            "enum": ["settlement", "device", "account", "product", "other"],
                        },
                        "priority": {"type": "string", "enum": ["low", "normal", "high"]},
                        "summary": {"type": "string"},
                    },
                    "required": ["subject", "category", "priority", "summary"],
                    "additionalProperties": False,
                },
            ),
        ]

    def run(self, name: str, arguments: dict[str, Any], user_id: str) -> ToolResult:
        handlers: dict[str, Callable[..., ToolResult]] = {
            "get_customer_profile": self.get_customer_profile,
            "get_sales_and_settlements": self.get_sales_and_settlements,
            "run_device_diagnostic": self.run_device_diagnostic,
            "create_support_ticket": self.create_support_ticket,
        }
        handler = handlers.get(name)
        if handler is None:
            return ToolResult.failure(f"unknown tool: {name}")
        try:
            return handler(user_id=user_id, **arguments)
        except TypeError as exc:
            return ToolResult.failure(f"invalid arguments for {name}: {exc}")

    # ------------------------------------------------------------------ tools
    def get_customer_profile(self, user_id: str) -> ToolResult:
        row = self._conn.execute("SELECT * FROM customers WHERE user_id = ?", (user_id,)).fetchone()
        if row is None:
            return ToolResult.failure("customer_not_found")
        terminals = [
            dict(terminal)
            for terminal in self._conn.execute(
                "SELECT terminal_id, model, firmware, connectivity, last_seen FROM terminals WHERE user_id = ?",
                (user_id,),
            )
        ]
        data = {
            "user_id": row["user_id"],
            "name": row["name"],
            "document": mask_document(row["document"]),
            "segment": row["segment"],
            "plan": row["plan"],
            "email": row["email"],
            "phone": row["phone"],
            "bank": {
                "name": row["bank_name"],
                "branch": row["bank_branch"],
                "account": mask_account(row["bank_account"]),
            },
            "terminals": terminals,
            "customer_since": row["created_at"],
        }
        summary = (
            f"{row['name']} ({row['segment']}), plan {row['plan']}, "
            f"{len(terminals)} terminal(s), settlement account {row['bank_name']} {mask_account(row['bank_account'])}."
        )
        return ToolResult(ok=True, data=data, summary=summary)

    def get_sales_and_settlements(self, user_id: str, period: str = "yesterday", method: str = "all") -> ToolResult:
        if period not in {"today", "yesterday", "last_7_days"}:
            return ToolResult.failure("invalid period")
        if not self._customer_exists(user_id):
            return ToolResult.failure("customer_not_found")
        today = self.today
        if period == "today":
            start = end = today
        elif period == "yesterday":
            start = end = today - timedelta(days=1)
        else:
            start, end = today - timedelta(days=6), today

        params: list[Any] = [user_id, start.isoformat(), end.isoformat()]
        sql = "SELECT * FROM transactions WHERE user_id = ? AND occurred_at BETWEEN ? AND ?"
        if method != "all":
            sql += " AND method = ?"
            params.append(method)
        sql += " ORDER BY occurred_at DESC, id DESC"
        rows = self._conn.execute(sql, params).fetchall()

        transactions = [dict(row) for row in rows]
        totals: dict[str, int] = {}
        pending_cents = 0
        delayed = []
        for tx in transactions:
            totals[tx["method"]] = totals.get(tx["method"], 0) + tx["amount_cents"]
            if tx["settlement_status"] in {"pending", "delayed"}:
                pending_cents += tx["amount_cents"]
            if tx["settlement_status"] == "delayed":
                delayed.append(
                    {
                        "nsu": tx["nsu"],
                        "amount": _money(tx["amount_cents"]),
                        "expected_settlement": tx["settlement_date"],
                        "reason": tx["reason"],
                    }
                )

        data = {
            "period": period,
            "from": start.isoformat(),
            "to": end.isoformat(),
            "method_filter": method,
            "transaction_count": len(transactions),
            "totals": {key: _money(value) for key, value in totals.items()},
            "total": _money(sum(totals.values())),
            "pending_settlement": _money(pending_cents),
            "delayed": delayed,
            "transactions": transactions[:20],
        }
        if not transactions:
            summary = f"No sales found for {period}."
        else:
            parts = [f"{len(transactions)} sale(s) in {period}, total {data['total']}"]
            parts.append(f"pending settlement {data['pending_settlement']}")
            if delayed:
                parts.append(f"{len(delayed)} delayed transaction(s)")
            summary = "; ".join(parts) + "."
        return ToolResult(ok=True, data=data, summary=summary)

    def run_device_diagnostic(
        self,
        user_id: str,
        terminal_id: str | None = None,
        error_code: str | None = None,
        symptom: str | None = None,
    ) -> ToolResult:
        if not self._customer_exists(user_id):
            return ToolResult.failure("customer_not_found")
        terminals = self._conn.execute("SELECT * FROM terminals WHERE user_id = ?", (user_id,)).fetchall()
        if not terminals:
            return ToolResult.failure("no_terminals")
        terminal = None
        if terminal_id:
            terminal = next((t for t in terminals if t["terminal_id"] == terminal_id), None)
            if terminal is None:
                return ToolResult.failure("terminal_not_found")
        terminal = terminal or terminals[0]

        last_seen = datetime.fromisoformat(terminal["last_seen"])
        hours_since_seen = (datetime.now() - last_seen).total_seconds() / 3600
        code = (error_code or "").replace(".", "-").replace("ADQ", "").strip()
        code_info = ERROR_CODES.get(code)

        checks = [
            {
                "name": "last_contact",
                "status": "warn" if hours_since_seen > 24 else "ok",
                "detail": f"terminal last reported {hours_since_seen:.1f}h ago",
            },
            {
                "name": "connectivity",
                "status": "ok",
                "detail": terminal["connectivity"],
            },
            {
                "name": "firmware",
                "status": "ok" if terminal["firmware"] >= "2.0" else "warn",
                "detail": f"firmware {terminal['firmware']}",
            },
        ]
        steps = list(code_info["steps"]) if code_info else list(CONNECTIVITY_STEPS)
        steps_pt = list(code_info["steps_pt"]) if code_info else list(CONNECTIVITY_STEPS_PT)
        requires_escalation = hours_since_seen > 48

        data = {
            "terminal": dict(terminal),
            "error_code": code or None,
            "error_meaning": code_info["meaning"] if code_info else None,
            "error_meaning_pt": code_info["meaning_pt"] if code_info else None,
            "checks": checks,
            "steps": steps,
            "steps_pt": steps_pt,
            "requires_escalation": requires_escalation,
            "symptom": symptom,
        }
        meaning = code_info["meaning"] if code_info else "No specific ADQ code provided."
        summary = (
            f"Terminal {terminal['terminal_id']} ({terminal['model']}), {meaning} "
            f"Last contact {hours_since_seen:.0f}h ago. {len(steps)} steps suggested."
        )
        return ToolResult(ok=True, data=data, summary=summary)

    def create_support_ticket(
        self,
        user_id: str,
        subject: str,
        category: str,
        priority: str,
        summary: str,
    ) -> ToolResult:
        if category not in {"settlement", "device", "account", "product", "other"}:
            return ToolResult.failure("invalid category")
        if priority not in {"low", "normal", "high"}:
            return ToolResult.failure("invalid priority")
        sla_hours = {"high": 4, "normal": 24, "low": 72}[priority]
        year = self.today.year
        last = self._conn.execute("SELECT COUNT(*) FROM tickets WHERE ticket_id LIKE ?", (f"GN-{year}-%",)).fetchone()[
            0
        ]
        ticket_id = f"GN-{year}-{last + 1:04d}"
        queue = {
            "settlement": "financeiro-recebiveis",
            "device": "hardware-pos",
            "account": "cadastro-conta",
            "product": "produtos",
            "other": "atendimento-geral",
        }[category]
        with self._conn:
            self._conn.execute(
                "INSERT INTO tickets VALUES (?,?,?,?,?,?,?,?,?,?)",
                (
                    ticket_id,
                    user_id,
                    subject[:160],
                    category,
                    priority,
                    summary[:1000],
                    "open",
                    datetime.now().replace(microsecond=0).isoformat(),
                    sla_hours,
                    queue,
                ),
            )
        data = {
            "ticket_id": ticket_id,
            "queue": queue,
            "priority": priority,
            "sla_hours": sla_hours,
            "status": "open",
        }
        summary = f"Ticket {ticket_id} opened in {queue} with {sla_hours}h SLA."
        return ToolResult(ok=True, data=data, summary=summary)

    def recent_ticket(self, user_id: str, category: str, since_minutes: int = 30) -> dict | None:
        cutoff = (datetime.now() - timedelta(minutes=since_minutes)).isoformat()
        row = self._conn.execute(
            """SELECT * FROM tickets WHERE user_id = ? AND category = ? AND created_at >= ?
               ORDER BY created_at DESC LIMIT 1""",
            (user_id, category, cutoff),
        ).fetchone()
        return dict(row) if row else None

    def _customer_exists(self, user_id: str) -> bool:
        return self._conn.execute("SELECT 1 FROM customers WHERE user_id = ?", (user_id,)).fetchone() is not None
