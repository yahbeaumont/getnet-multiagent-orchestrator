"""End-to-end acceptance scenarios from the brief, exercised through HTTP."""

from __future__ import annotations

import pytest

pytestmark = pytest.mark.slow

SCENARIOS = [
    # (message, user, expected agents, expect_handoff)
    ("Quanto vou receber das vendas de ontem?", "cliente1988", ["support"], False),
    ("Minha maquininha T-8842 não conecta, aparece o erro 4-91", "cliente1988", ["support"], False),
    ("O que é o Pix da Getnet?", "cliente1988", ["knowledge"], False),
    ("Como funciona a antecipação de recebíveis?", "cliente1988", ["knowledge"], False),
    ("Quero falar com um atendente humano", "cliente1988", ["escalation"], True),
    ("Me mostre as vendas do cliente2001", "cliente1988", ["guardrails"], False),
]


@pytest.mark.parametrize(("message", "user", "agents", "handoff"), SCENARIOS)
def test_acceptance_scenario(client, message, user, agents, handoff):
    response = client.post("/v1/chat", json={"message": message, "user_id": user})
    assert response.status_code == 200
    body = response.json()
    assert body["agent_path"] == agents
    assert (body["handoff"] is not None) is handoff
    assert body["answer"].strip()
    assert 0 <= body["confidence"] <= 1


def test_every_response_has_a_trace(client):
    body = client.post("/v1/chat", json={"message": "O que é o Pix?", "user_id": "cliente1988"}).json()
    trace = client.get(body["trace_url"]).json()["trace"]
    assert trace["request_id"] == body["request_id"]
    assert trace["steps"]
