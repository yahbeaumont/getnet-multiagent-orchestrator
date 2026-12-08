"""The demo fixture is date-relative, so it must follow the calendar day."""

from __future__ import annotations

import sqlite3
from datetime import date
from pathlib import Path

from app.db import init_db, now_iso


def _insert_ticket(conn: sqlite3.Connection, ticket_id: str = "TCK-0001") -> None:
    with conn:
        conn.execute(
            "INSERT INTO tickets VALUES (?,?,?,?,?,?,?,?,?,?)",
            (
                ticket_id,
                "cliente1988",
                "Terminal sem sinal",
                "hardware",
                "high",
                "Terminal T-8842 sem conexão desde ontem.",
                "open",
                now_iso(),
                4,
                "field-service",
            ),
        )


def _transaction_dates(conn: sqlite3.Connection, user_id: str = "cliente1988") -> set[str]:
    return {row[0] for row in conn.execute("SELECT occurred_at FROM transactions WHERE user_id = ?", (user_id,))}


def test_reseeds_relative_fixture_when_the_day_changes(tmp_path: Path) -> None:
    db_path = tmp_path / "demo.sqlite3"
    first = init_db(db_path, today=date(2026, 12, 4))
    baseline = first.execute("SELECT COUNT(*) FROM transactions").fetchone()[0]
    _insert_ticket(first)
    first.close()

    second = init_db(db_path, today=date(2026, 12, 8))
    try:
        assert "2026-12-07" in _transaction_dates(second)
        assert "2026-12-03" not in _transaction_dates(second)
        assert second.execute("SELECT COUNT(*) FROM transactions").fetchone()[0] == baseline
        assert second.execute("SELECT COUNT(*) FROM tickets WHERE ticket_id = 'TCK-0001'").fetchone()[0] == 1
    finally:
        second.close()


def test_keeps_fixture_when_the_day_is_unchanged(tmp_path: Path) -> None:
    db_path = tmp_path / "demo.sqlite3"
    first = init_db(db_path, today=date(2026, 12, 4))
    baseline = first.execute("SELECT COUNT(*) FROM transactions").fetchone()[0]
    first.close()

    second = init_db(db_path, today=date(2026, 12, 4))
    try:
        assert second.execute("SELECT COUNT(*) FROM transactions").fetchone()[0] == baseline
        assert _transaction_dates(second) == {"2026-12-03", "2026-12-02", "2026-12-04"}
    finally:
        second.close()


def test_reseeds_a_database_created_before_the_meta_table(tmp_path: Path) -> None:
    db_path = tmp_path / "legacy.sqlite3"
    first = init_db(db_path, today=date(2026, 12, 4))
    baseline = first.execute("SELECT COUNT(*) FROM transactions").fetchone()[0]
    with first:
        first.execute("DELETE FROM meta")
    first.close()

    second = init_db(db_path, today=date(2026, 12, 8))
    try:
        assert "2026-12-07" in _transaction_dates(second)
        assert second.execute("SELECT COUNT(*) FROM transactions").fetchone()[0] == baseline
    finally:
        second.close()
