"""Shared fixtures. Every test runs without network and without an API key."""

from __future__ import annotations

import sqlite3
from datetime import date
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.core.config import ROOT_DIR, Settings
from app.db import init_db
from app.main import create_app

INDEX_DIR = ROOT_DIR / "data" / "index"


@pytest.fixture(scope="session")
def fixed_today() -> date:
    return date(2026, 12, 4)


@pytest.fixture()
def conn(tmp_path: Path, fixed_today: date) -> sqlite3.Connection:
    connection = init_db(tmp_path / "test.sqlite3", today=fixed_today)
    yield connection
    connection.close()


@pytest.fixture()
def settings(tmp_path: Path) -> Settings:
    return Settings(
        llm_provider="none",
        index_dir=INDEX_DIR,
        db_path=tmp_path / "app.sqlite3",
        rate_limit_per_minute=1000,
        environment="test",
        log_level="WARNING",
    )


@pytest.fixture(scope="session")
def client() -> TestClient:
    import tempfile

    tmp = Path(tempfile.mkdtemp(prefix="getnet-test-"))
    config = Settings(
        llm_provider="none",
        index_dir=INDEX_DIR,
        db_path=tmp / "app.sqlite3",
        rate_limit_per_minute=1000,
        environment="test",
        log_level="WARNING",
    )
    with TestClient(create_app(config)) as test_client:
        yield test_client


@pytest.fixture()
def index_ready() -> bool:
    return (INDEX_DIR / "chunks.jsonl").exists()
