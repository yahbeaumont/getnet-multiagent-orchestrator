"""Knowledge index: BM25 statistics, optional dense vectors and persistence.

The index is deliberately small and inspectable. A vector database would be justified
only after the corpus and the query volume grow; here a JSONL file plus a `.npy` matrix
keeps startup under a second and makes the retrieval step explainable in the demo.
"""

from __future__ import annotations

import json
import math
from collections import Counter
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from app.core.text import tokenize
from app.rag.corpus import Chunk


class BM25:
    """Okapi BM25 with k1=1.5 and b=0.75 (standard defaults for short web chunks)."""

    def __init__(
        self,
        tokenized: list[list[str]],
        *,
        k1: float = 1.5,
        b: float = 0.75,
        idf: dict[str, float] | None = None,
    ) -> None:
        self.k1 = k1
        self.b = b
        self.doc_freqs = [Counter(tokens) for tokens in tokenized]
        self.doc_len = np.array([len(tokens) for tokens in tokenized], dtype=np.float32)
        self.avgdl = float(self.doc_len.mean()) if len(tokenized) else 0.0
        if idf is not None:
            self.idf = idf
        else:
            document_frequency: Counter[str] = Counter()
            for freqs in self.doc_freqs:
                document_frequency.update(freqs.keys())
            total = len(tokenized)
            self.idf = {
                term: math.log(1 + (total - freq + 0.5) / (freq + 0.5)) for term, freq in document_frequency.items()
            }

    def scores(self, query_tokens: list[str]) -> np.ndarray:
        if not self.doc_freqs:
            return np.zeros(0, dtype=np.float32)
        result = np.zeros(len(self.doc_freqs), dtype=np.float32)
        for term in query_tokens:
            idf = self.idf.get(term)
            if idf is None:
                continue
            for index, freqs in enumerate(self.doc_freqs):
                frequency = freqs.get(term, 0)
                if not frequency:
                    continue
                length_norm = 1 - self.b + self.b * (self.doc_len[index] / (self.avgdl or 1.0))
                result[index] += idf * (frequency * (self.k1 + 1)) / (frequency + self.k1 * length_norm)
        return result

    def to_dict(self) -> dict:
        return {
            "k1": self.k1,
            "b": self.b,
            "idf": self.idf,
            "doc_len": self.doc_len.tolist(),
            "avgdl": self.avgdl,
            "doc_freqs": [dict(freqs) for freqs in self.doc_freqs],
        }

    @classmethod
    def from_dict(cls, payload: dict) -> BM25:
        instance = cls.__new__(cls)
        instance.k1 = payload["k1"]
        instance.b = payload["b"]
        instance.idf = payload["idf"]
        instance.doc_len = np.array(payload["doc_len"], dtype=np.float32)
        instance.avgdl = payload["avgdl"]
        instance.doc_freqs = [Counter(freqs) for freqs in payload["doc_freqs"]]
        return instance


class HashingEmbedder:
    """Deterministic feature-hashing embedder (word unigrams + char trigrams).

    It gives the retriever a dense channel with zero external dependencies and zero
    network calls. It is weaker than a trained model; `EMBEDDINGS_BACKEND=openai` can be
    added by implementing the same `embed()` contract.
    """

    def __init__(self, dim: int = 512) -> None:
        self.dim = dim

    def embed(self, text: str) -> np.ndarray:
        vector = np.zeros(self.dim, dtype=np.float32)
        normalized = text.lower()
        tokens = tokenize(normalized, keep_stopwords=False)
        grams = [f"w:{token}" for token in tokens]
        compact = f" {normalized} "
        grams.extend(f"c:{compact[i : i + 3]}" for i in range(max(0, len(compact) - 2)))
        for gram in grams:
            digest = 0
            for char in gram.encode():
                digest = (digest * 131 + char) & 0xFFFFFFFF
            index = digest % self.dim
            sign = 1.0 if (digest >> 31) & 1 else -1.0
            vector[index] += sign
        norm = float(np.linalg.norm(vector))
        return vector / norm if norm else vector

    def embed_many(self, texts: list[str]) -> np.ndarray:
        if not texts:
            return np.zeros((0, self.dim), dtype=np.float32)
        return np.vstack([self.embed(text) for text in texts])


@dataclass
class IndexStats:
    chunks: int
    documents: int
    bm25: bool
    dense: bool
    languages: dict[str, int]


class KnowledgeIndex:
    def __init__(
        self,
        chunks: list[Chunk],
        bm25: BM25,
        vectors: np.ndarray | None = None,
        embedder: HashingEmbedder | None = None,
    ) -> None:
        self.chunks = chunks
        self.bm25 = bm25
        self.vectors = vectors
        self.embedder = embedder
        self._chunk_tokens = [set(tokenize(self._indexable(chunk))) for chunk in chunks]
        self._tokens_by_id = {chunk.chunk_id: tokens for chunk, tokens in zip(chunks, self._chunk_tokens, strict=True)}

    @staticmethod
    def _indexable(chunk: Chunk) -> str:
        """Title and heading breadcrumb are part of the searchable text.

        Product names usually live in headings ("Soluções Get Smart"), not in the
        paragraph body; indexing them lifts the right section above generic pages.
        """
        # Title repeated twice acts as a field boost: a page about "Get Smart" should
        # outrank a generic page that merely mentions the word once in a paragraph.
        return f"{chunk.title} {chunk.title} {chunk.section} {chunk.text}"

    @classmethod
    def build(cls, chunks: list[Chunk], *, dense: bool = True, dim: int = 512) -> KnowledgeIndex:
        indexable = [cls._indexable(chunk) for chunk in chunks]
        tokenized = [tokenize(text) for text in indexable]
        bm25 = BM25(tokenized)
        embedder = HashingEmbedder(dim) if dense else None
        vectors = embedder.embed_many(indexable) if embedder else None
        return cls(chunks, bm25, vectors, embedder)

    def save(self, directory: Path) -> None:
        directory.mkdir(parents=True, exist_ok=True)
        with (directory / "chunks.jsonl").open("w", encoding="utf-8") as handle:
            for chunk in self.chunks:
                handle.write(json.dumps(chunk.to_dict(), ensure_ascii=False) + "\n")
        (directory / "bm25.json").write_text(json.dumps(self.bm25.to_dict(), ensure_ascii=False), encoding="utf-8")
        meta = {
            "chunks": len(self.chunks),
            "dense": self.vectors is not None,
            "dim": self.embedder.dim if self.embedder else 0,
        }
        (directory / "index.json").write_text(json.dumps(meta), encoding="utf-8")
        if self.vectors is not None:
            np.save(directory / "vectors.npy", self.vectors)

    @classmethod
    def load(cls, directory: Path) -> KnowledgeIndex:
        chunks_path = directory / "chunks.jsonl"
        if not chunks_path.exists():
            raise FileNotFoundError(f"knowledge index not found at {chunks_path}")
        chunks = [
            Chunk(**json.loads(line)) for line in chunks_path.read_text(encoding="utf-8").splitlines() if line.strip()
        ]
        bm25 = BM25.from_dict(json.loads((directory / "bm25.json").read_text(encoding="utf-8")))
        vectors = None
        embedder = None
        vectors_path = directory / "vectors.npy"
        if vectors_path.exists():
            vectors = np.load(vectors_path)
            meta = json.loads((directory / "index.json").read_text(encoding="utf-8"))
            embedder = HashingEmbedder(int(meta.get("dim", 512)))
        return cls(chunks, bm25, vectors, embedder)

    def stats(self) -> IndexStats:
        languages: Counter[str] = Counter(chunk.lang for chunk in self.chunks)
        return IndexStats(
            chunks=len(self.chunks),
            documents=len({chunk.doc_id for chunk in self.chunks}),
            bm25=True,
            dense=self.vectors is not None,
            languages=dict(languages),
        )

    def term_coverage(self, query_tokens: list[str], index: int) -> float:
        """IDF-weighted share of query terms present in the chunk.

        Rare terms (product names, 'antecipacao') weigh more than common ones
        ('machine'), which keeps generic pages from outranking specific ones.
        """
        if not query_tokens:
            return 0.0
        chunk_tokens = self._chunk_tokens[index]
        default_weight = sum(self.bm25.idf.values()) / len(self.bm25.idf) if self.bm25.idf else 1.0
        total_weight = 0.0
        matched_weight = 0.0
        for token in set(query_tokens):
            # Unknown terms still count: otherwise a single common word ("world")
            # would give a perfect coverage score to an unrelated question.
            weight = self.bm25.idf.get(token, default_weight)
            total_weight += weight
            if token in chunk_tokens:
                matched_weight += weight
        return matched_weight / total_weight if total_weight else 0.0

    def unknown_ratio(self, query_tokens: list[str]) -> float:
        """Share of query terms that never appear in the corpus."""
        unique = set(query_tokens)
        if not unique:
            return 0.0
        unknown = sum(1 for token in unique if token not in self.bm25.idf)
        return unknown / len(unique)

    def matched_term_count(self, query_tokens: Iterable[str], chunk_id: str) -> int:
        """How many distinct query terms the chunk actually contains."""
        chunk_tokens = self._tokens_by_id.get(chunk_id, set())
        return len({token for token in query_tokens if token in chunk_tokens})
