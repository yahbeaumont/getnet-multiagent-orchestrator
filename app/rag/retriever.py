"""Hybrid retriever: BM25 + dense vectors fused with reciprocal rank fusion (RRF)."""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from app.core.text import tokenize
from app.rag.corpus import Chunk
from app.rag.store import KnowledgeIndex
from app.rag.synonyms import expand_query

RRF_K = 60


@dataclass
class RetrievedChunk:
    chunk: Chunk
    score: float
    relevance: float
    bm25_rank: int | None
    dense_rank: int | None

    def citation(self) -> dict[str, str]:
        return {
            "chunk_id": self.chunk.chunk_id,
            "title": self.chunk.title,
            "url": self.chunk.url,
            "section": self.chunk.section,
        }


class HybridRetriever:
    def __init__(self, index: KnowledgeIndex, *, min_score: float = 0.28) -> None:
        self.index = index
        self.min_score = min_score

    def search(self, query: str, *, k: int = 6, lang: str | None = None, expand: bool = False) -> list[RetrievedChunk]:
        expanded = expand_query(query) if expand else query
        tokens = tokenize(expanded)
        if not tokens or not self.index.chunks:
            return []
        bm25_scores = self.index.bm25.scores(tokens)
        dense_scores = self._dense_scores(expanded)

        bm25_order = list(np.argsort(-bm25_scores))
        dense_order = list(np.argsort(-dense_scores)) if dense_scores is not None else []
        fused: dict[int, float] = {}
        for rank, index in enumerate(bm25_order):
            if bm25_scores[index] <= 0:
                continue
            fused[index] = fused.get(index, 0.0) + 1.0 / (RRF_K + rank + 1)
        for rank, index in enumerate(dense_order):
            if dense_scores is not None and dense_scores[index] <= 0:
                continue
            fused[index] = fused.get(index, 0.0) + 1.0 / (RRF_K + rank + 1)

        results: list[RetrievedChunk] = []
        unknown_ratio = self.index.unknown_ratio(tokens)
        for index, rrf_score in fused.items():
            chunk = self.index.chunks[index]
            coverage = self.index.term_coverage(tokens, index)
            normalized_bm25 = min(1.0, float(bm25_scores[index]) / 15.0)
            # Coverage is convex: a chunk that matches half of the question is not
            # "half relevant", it is usually the wrong page. Unknown query terms (a city,
            # a person) are penalised because they are strong off-topic signals.
            relevance = (0.75 * coverage**1.2 + 0.25 * normalized_bm25) * (1 - 0.4 * unknown_ratio)
            if lang and chunk.lang == lang:
                relevance = min(1.0, relevance * 1.08)
            results.append(
                RetrievedChunk(
                    chunk=chunk,
                    score=rrf_score,
                    relevance=relevance,
                    bm25_rank=bm25_order.index(index) + 1 if bm25_scores[index] > 0 else None,
                    dense_rank=dense_order.index(index) + 1
                    if dense_scores is not None and dense_scores[index] > 0
                    else None,
                )
            )
        results.sort(key=lambda item: (item.relevance, item.score), reverse=True)
        return results[:k]

    def search_with_fallback(
        self, query: str, *, k: int = 6, lang: str | None = None, fallback_at: float = 0.35
    ) -> tuple[list[RetrievedChunk], str]:
        """Try the literal query first; expand bilingually only when recall is weak.

        Precision-first matters here: expansion adds Portuguese synonyms that can pull
        generic pages ("Taxas") above the right one, so it is a fallback, not the default.
        """
        results = self.search(query, k=k, lang=lang)
        if self.best_relevance(results) >= fallback_at:
            return results, "literal"
        expanded = self.search(query, k=k, lang=lang, expand=True)
        if self.best_relevance(expanded) > self.best_relevance(results):
            return expanded, "expanded"
        return results, "literal"

    def _dense_scores(self, query: str) -> np.ndarray | None:
        if self.index.vectors is None or self.index.embedder is None:
            return None
        query_vector = self.index.embedder.embed(query)
        return self.index.vectors @ query_vector

    def best_relevance(self, results: list[RetrievedChunk]) -> float:
        return max((item.relevance for item in results), default=0.0)

    def is_confident(self, results: list[RetrievedChunk]) -> bool:
        return bool(results) and self.best_relevance(results) >= self.min_score
