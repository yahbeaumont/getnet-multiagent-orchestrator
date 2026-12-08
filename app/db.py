"""SQLite fixture database for the Customer Support Agent.

This is a demo dataset, not production data: names, documents and transactions are
synthetic and seeded relative to "today" so the settlement scenario always has a
yesterday with sales. The schema is intentionally small and the tools only expose
parameterised queries scoped by `user_id`.

Because the fixture is date-relative, a database created yesterday would answer
"no sales yesterday" today. `init_db` stores the seed date in the `meta` table and
re-seeds the synthetic transactions when the calendar day changes; tickets (the
operational records) are preserved across re-seeds.
"""

from __future__ import annotations

import sqlite3
from datetime import date, datetime, timedelta
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS customers (
    user_id      TEXT PRIMARY KEY,
    name         TEXT NOT NULL,
    document     TEXT NOT NULL,
    segment      TEXT NOT NULL,
    plan         TEXT NOT NULL,
    email        TEXT NOT NULL,
    phone        TEXT NOT NULL,
    bank_name    TEXT NOT NULL,
    bank_branch  TEXT NOT NULL,
    bank_account TEXT NOT NULL,
    created_at   TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS terminals (
    terminal_id   TEXT PRIMARY KEY,
    user_id       TEXT NOT NULL REFERENCES customers(user_id),
    model         TEXT NOT NULL,
    serial        TEXT NOT NULL,
    firmware      TEXT NOT NULL,
    connectivity  TEXT NOT NULL,
    last_seen     TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS transactions (
    id                INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id           TEXT NOT NULL REFERENCES customers(user_id),
    terminal_id       TEXT NOT NULL REFERENCES terminals(terminal_id),
    occurred_at       TEXT NOT NULL,
    method            TEXT NOT NULL,
    amount_cents      INTEGER NOT NULL,
    installments      INTEGER NOT NULL DEFAULT 1,
    status            TEXT NOT NULL,
    settlement_date   TEXT NOT NULL,
    settlement_status TEXT NOT NULL,
    reason            TEXT,
    nsu               TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS tickets (
    ticket_id   TEXT PRIMARY KEY,
    user_id     TEXT NOT NULL,
    subject     TEXT NOT NULL,
    category    TEXT NOT NULL,
    priority    TEXT NOT NULL,
    summary     TEXT NOT NULL,
    status      TEXT NOT NULL,
    created_at  TEXT NOT NULL,
    sla_hours   INTEGER NOT NULL,
    queue       TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_tx_user_date ON transactions(user_id, occurred_at);
CREATE INDEX IF NOT EXISTS idx_tickets_user ON tickets(user_id, created_at);

CREATE TABLE IF NOT EXISTS meta (
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
"""


def business_days_after(start: date, days: int) -> date:
    current = start
    added = 0
    while added < days:
        current += timedelta(days=1)
        if current.weekday() < 5:
            added += 1
    return current


def _tx(
    user_id: str,
    terminal_id: str,
    occurred_at: date,
    method: str,
    amount_cents: int,
    settlement: date,
    settlement_status: str,
    nsu: str,
    *,
    installments: int = 1,
    status: str = "approved",
    reason: str | None = None,
) -> tuple:
    return (
        user_id,
        terminal_id,
        occurred_at.isoformat(),
        method,
        amount_cents,
        installments,
        status,
        settlement.isoformat(),
        settlement_status,
        reason,
        nsu,
    )


def seed(conn: sqlite3.Connection, today: date | None = None) -> None:
    today = today or date.today()
    yesterday = today - timedelta(days=1)
    two_days_ago = today - timedelta(days=2)

    customers = [
        (
            "cliente1988",
            "Maria Oliveira",
            "12.345.678/0001-90",
            "Padaria Pão Dourado (PJ)",
            "Get Smart + Get Clássica",
            "maria@paodourado.example",
            "+55 51 99999-1988",
            "Banco Santander (033)",
            "0123",
            "12345678-9",
            "2024-03-11",
        ),
        (
            "cliente2001",
            "João Pereira",
            "98.765.432/0001-10",
            "Mercado do João (MEI)",
            "Get Clássica",
            "joao@mercadodjoao.example",
            "+55 51 98888-2001",
            "Banco do Brasil (001)",
            "4455",
            "87654321-0",
            "2023-08-02",
        ),
    ]

    terminals = [
        (
            "T-8842",
            "cliente1988",
            "Get Smart",
            "SM-2024-8842",
            "3.2.1",
            "chip 4G + Wi-Fi",
            f"{yesterday.isoformat()}T18:42:00",
        ),
        (
            "T-1180",
            "cliente1988",
            "Get Clássica",
            "CL-2023-1180",
            "1.9.4",
            "chip 4G + Wi-Fi",
            f"{two_days_ago.isoformat()}T11:05:00",
        ),
        ("T-5521", "cliente2001", "Get Clássica", "CL-2022-5521", "1.9.4", "chip 4G", f"{today.isoformat()}T08:12:00"),
    ]

    transactions = [
        # Yesterday: the settlement scenario used by the brief.
        _tx(
            "cliente1988", "T-8842", yesterday, "credit", 124000, business_days_after(yesterday, 2), "pending", "884201"
        ),
        _tx("cliente1988", "T-8842", yesterday, "debit", 38050, business_days_after(yesterday, 1), "settled", "884202"),
        _tx("cliente1988", "T-1180", yesterday, "pix", 25000, yesterday, "settled", "884203"),
        _tx(
            "cliente1988",
            "T-8842",
            yesterday,
            "credit",
            60000,
            business_days_after(yesterday, 4),
            "delayed",
            "884204",
            installments=3,
            reason="Pre-chargeback risk review — expected release after manual analysis",
        ),
        # Last seven days, for the "last_7_days" period.
        _tx(
            "cliente1988",
            "T-1180",
            two_days_ago,
            "credit",
            89990,
            business_days_after(two_days_ago, 2),
            "settled",
            "884190",
        ),
        _tx(
            "cliente1988",
            "T-8842",
            two_days_ago,
            "debit",
            12000,
            business_days_after(two_days_ago, 1),
            "settled",
            "884191",
        ),
        _tx("cliente1988", "T-8842", today, "credit", 45900, business_days_after(today, 2), "pending", "884210"),
        # Another merchant, to prove tool scoping.
        _tx(
            "cliente2001", "T-5521", yesterday, "credit", 50000, business_days_after(yesterday, 2), "pending", "552101"
        ),
    ]

    with conn:
        # Transactions are synthetic and date-relative: drop the previous seed so a
        # day rollover does not duplicate rows.
        conn.execute("DELETE FROM transactions")
        conn.executemany("INSERT OR REPLACE INTO customers VALUES (?,?,?,?,?,?,?,?,?,?,?)", customers)
        conn.executemany("INSERT OR REPLACE INTO terminals VALUES (?,?,?,?,?,?,?)", terminals)
        conn.executemany(
            """INSERT INTO transactions
               (user_id, terminal_id, occurred_at, method, amount_cents, installments, status,
                settlement_date, settlement_status, reason, nsu)
               VALUES (?,?,?,?,?,?,?,?,?,?,?)""",
            transactions,
        )
        conn.execute(
            "INSERT INTO meta (key, value) VALUES ('seed_date', ?) "
            "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (today.isoformat(),),
        )


def init_db(path: Path, today: date | None = None, *, reset: bool = False) -> sqlite3.Connection:
    path.parent.mkdir(parents=True, exist_ok=True)
    if reset and path.exists():
        path.unlink()
    conn = sqlite3.connect(path, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.executescript(SCHEMA)
    current_day = (today or date.today()).isoformat()
    count = conn.execute("SELECT COUNT(*) FROM customers").fetchone()[0]
    seeded_on = conn.execute("SELECT value FROM meta WHERE key = 'seed_date'").fetchone()
    if count == 0 or seeded_on is None or seeded_on[0] != current_day:
        seed(conn, today)
    return conn


def now_iso() -> str:
    return datetime.now().replace(microsecond=0).isoformat()
