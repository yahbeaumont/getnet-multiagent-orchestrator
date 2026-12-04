"""Knowledge Agent tests: extractive grounding, abstention, citation hygiene and web branch."""

from __future__ import annotations

from pathlib import Path

import pytest

from app.agents.base import AgentContext
from app.agents.knowledge import KnowledgeAgent
from app.core.config import Settings
from app.llm.client import NullLLM
from app.rag.retriever import HybridRetriever
from app.rag.store import KnowledgeIndex
from app.tools.base import ToolResult
from app.tools.web_search import WebSearch

INDEX_DIR = Path(__file__).resolve().parents[1] / "data" / "index"
needs_index = pytest.mark.skipif(not (INDEX_DIR / "chunks.jsonl").exists(), reason="index not built")


def _settings() -> Settings:
    return Settings(llm_provider="none", web_search_provider="disabled")


def _ctx(message: str, language: str = "pt") -> AgentContext:
    return AgentContext(
        request_id="r1", conversation_id="c1", user_id="cliente1988", message=message, language=language
    )


@needs_index
def test_extractive_answer_cites_retrieved_chunks():
    retriever = HybridRetriever(KnowledgeIndex.load(INDEX_DIR))
    agent = KnowledgeAgent(retriever, WebSearch(_settings()), NullLLM(), _settings())
    result = agent.run(_ctx("O que é a antecipação de recebíveis da Getnet?"))
    assert result.answer
    assert result.citations
    valid = {citation.chunk_id for citation in result.citations}
    assert "[" in result.answer
    assert any(f"[{chunk_id}]" in result.answer for chunk_id in valid)


@needs_index
def test_abstains_on_out_of_corpus_question():
    retriever = HybridRetriever(KnowledgeIndex.load(INDEX_DIR))
    agent = KnowledgeAgent(retriever, WebSearch(_settings()), NullLLM(), _settings())
    result = agent.run(_ctx("Qual é a capital da Mongólia?"))
    assert result.abstained is True
    assert result.notes["reason"] in {"insufficient_evidence", "rerank_insufficient"}


@needs_index
def test_english_question_gets_english_lead():
    retriever = HybridRetriever(KnowledgeIndex.load(INDEX_DIR))
    agent = KnowledgeAgent(retriever, WebSearch(_settings()), NullLLM(), _settings())
    result = agent.run(_ctx("How does Getnet anticipation work?", language="en"))
    assert result.abstained or result.answer.startswith("According to Getnet")


@needs_index
def test_live_weather_uses_structured_api(monkeypatch):
    from app.agents import knowledge as knowledge_module

    fake = {
        "source": "open-meteo.com",
        "location": "Porto Alegre, Brasil",
        "days": [
            {
                "date": "2026-12-04",
                "min_c": 15,
                "max_c": 28,
                "rain_probability": 10,
                "condition": "cloudy",
                "condition_pt": "nublado",
            },
            {
                "date": "2026-12-05",
                "min_c": 14,
                "max_c": 29,
                "rain_probability": 0,
                "condition": "overcast",
                "condition_pt": "encoberto",
            },
        ],
    }
    monkeypatch.setattr(knowledge_module, "wants_weather", lambda _: True)
    monkeypatch.setattr(
        WebSearch, "run", lambda self, args: ToolResult(ok=True, data={"live": fake, "results": []}, summary="ok")
    )

    retriever = HybridRetriever(KnowledgeIndex.build([], dense=False))
    agent = KnowledgeAgent(retriever, WebSearch(_settings()), NullLLM(), _settings())
    result = agent.run(_ctx("Qual a previsão do tempo amanhã?"))
    assert "05/12/2026" in result.answer
    assert "encoberto" in result.answer
    assert result.citations[0].source == "web"


@needs_index
def test_citation_sanitizer_removes_unknown_ids():
    from app.agents.knowledge import _sanitize_citations

    cleaned, invalid = _sanitize_citations("Fato suportado [abc-0001] e inventado [fake-9999].", {"abc-0001"})
    assert "[abc-0001]" in cleaned
    assert "fake-9999" not in cleaned
    assert invalid == {"fake-9999"}
