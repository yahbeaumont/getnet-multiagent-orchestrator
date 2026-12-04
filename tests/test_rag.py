"""RAG unit tests: chunking, index behaviour and retrieval quality guards."""

from __future__ import annotations

from pathlib import Path

import pytest

from app.rag.corpus import Document, build_chunks, chunk_markdown, trim_site_chrome
from app.rag.retriever import HybridRetriever
from app.rag.store import KnowledgeIndex

INDEX_DIR = Path(__file__).resolve().parents[1] / "data" / "index"
needs_index = pytest.mark.skipif(not (INDEX_DIR / "chunks.jsonl").exists(), reason="index not built")


def test_trim_site_chrome_cuts_navigation():
    text = (
        "Menu Produtos Soluções Para você\n\nQuero ser cliente\n\nAVANÇAR\n\n"
        "Conteúdo útil sobre Pix na Getnet.\n\nMapa do site\n\nConteúdo duplicado do rodapé."
    )
    trimmed = trim_site_chrome(text)
    assert "Conteúdo útil sobre Pix" in trimmed
    assert "AVANÇAR" not in trimmed
    assert "Quero ser cliente" not in trimmed
    assert "rodapé" not in trimmed


def test_chunking_respects_size_and_overlap():
    paragraphs = "\n\n".join(f"Parágrafo {index} com conteúdo relevante sobre taxas e prazos." for index in range(40))
    chunks = chunk_markdown(paragraphs, target_chars=300, overlap_chars=60)
    assert len(chunks) > 2
    assert all(len(body) <= 420 for _, body in chunks)
    # Consecutive chunks share a tail window (overlap), so boundary sentences remain findable.
    tail = chunks[0][1][-60:]
    assert tail.split()[-1] in chunks[1][1]


def test_build_chunks_generates_stable_ids():
    document = Document(
        doc_id="doc",
        url="https://example.test/page",
        title="Página de Teste",
        lang="pt",
        fetched_at="2026-12-04",
        markdown="# Título\n\n" + "\n\n".join("Conteúdo " * 30 for _ in range(4)),
    )
    first = build_chunks([document])
    second = build_chunks([document])
    assert [chunk.chunk_id for chunk in first] == [chunk.chunk_id for chunk in second]
    assert all(chunk.url == document.url for chunk in first)


@needs_index
def test_retriever_finds_get_smart_page():
    retriever = HybridRetriever(KnowledgeIndex.load(INDEX_DIR))
    results = retriever.search("diferença entre Get Clássica e Get Smart", k=6)
    assert results
    urls = " ".join(item.chunk.url for item in results[:3])
    assert "get-smart" in urls or "maquininha" in urls


def test_retriever_returns_nothing_for_empty_index():
    retriever = HybridRetriever(KnowledgeIndex.build([], dense=False))
    assert retriever.search("qualquer coisa") == []
    assert retriever.search_with_fallback("qualquer coisa")[0] == []


@needs_index
def test_bilingual_expansion_is_a_fallback():
    retriever = HybridRetriever(KnowledgeIndex.load(INDEX_DIR))
    results, mode = retriever.search_with_fallback("settlement time for credit sales", k=6)
    assert mode in {"literal", "expanded"}
    assert results
