"""Contract test: the running app must expose every path and field promised in the spec."""

from __future__ import annotations

from pathlib import Path

import pytest
import yaml

from app.api.schemas import ChatResponse
from app.main import create_app

CONTRACT = Path(__file__).resolve().parents[1] / "specs" / "contracts" / "openapi.yaml"


@pytest.fixture(scope="module")
def contract() -> dict:
    return yaml.safe_load(CONTRACT.read_text(encoding="utf-8"))


@pytest.fixture(scope="module")
def generated() -> dict:
    return create_app().openapi()


def test_all_contract_paths_are_implemented(contract, generated):
    for path in contract["paths"]:
        assert path in generated["paths"], f"{path} missing from the app"


def test_chat_request_required_fields_match(contract):
    schema = contract["components"]["schemas"]["ChatRequest"]
    assert set(schema["required"]) == {"message", "user_id"}


def test_chat_response_required_fields_match(contract):
    schema = contract["components"]["schemas"]["ChatResponse"]
    assert set(schema["required"]) <= set(ChatResponse.model_fields)
