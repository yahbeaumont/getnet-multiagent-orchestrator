"""Language-aware text helpers shared by retrieval, guardrails and agents."""

from __future__ import annotations

import json
import re
import unicodedata
from typing import Any

TOKEN_RE = re.compile(r"[a-z0-9]+(?:[.,][0-9]+)*")
SENTENCE_RE = re.compile(r"(?<=[.!?])\s+")
WHITESPACE_RE = re.compile(r"[ \t]+")

PT_STOPWORDS = {
    "a",
    "ao",
    "aos",
    "as",
    "com",
    "como",
    "da",
    "das",
    "de",
    "do",
    "dos",
    "e",
    "ela",
    "ele",
    "em",
    "entre",
    "era",
    "essa",
    "esse",
    "esta",
    "este",
    "eu",
    "foi",
    "ha",
    "isso",
    "isto",
    "ja",
    "mais",
    "mas",
    "me",
    "mesmo",
    "meu",
    "minha",
    "muito",
    "na",
    "nao",
    "nas",
    "no",
    "nos",
    "o",
    "os",
    "ou",
    "para",
    "pela",
    "pelo",
    "por",
    "qual",
    "quando",
    "que",
    "quem",
    "se",
    "sem",
    "ser",
    "seu",
    "sua",
    "tem",
    "ter",
    "um",
    "uma",
    "voce",
    "vou",
    "preciso",
    "quero",
    "posso",
    "fazer",
    "funciona",
    "sobre",
}
EN_STOPWORDS = {
    "a",
    "about",
    "an",
    "and",
    "are",
    "as",
    "at",
    "be",
    "been",
    "but",
    "by",
    "can",
    "could",
    "did",
    "do",
    "does",
    "for",
    "from",
    "had",
    "has",
    "have",
    "how",
    "i",
    "if",
    "in",
    "into",
    "is",
    "it",
    "its",
    "me",
    "my",
    "no",
    "not",
    "of",
    "on",
    "or",
    "should",
    "so",
    "that",
    "the",
    "their",
    "them",
    "then",
    "there",
    "these",
    "they",
    "this",
    "to",
    "was",
    "we",
    "were",
    "what",
    "when",
    "where",
    "which",
    "who",
    "why",
    "will",
    "with",
    "would",
    "you",
    "your",
    "need",
    "want",
    "make",
    "work",
}
STOPWORDS = PT_STOPWORDS | EN_STOPWORDS

PT_MARKERS = {"nao", "como", "quando", "porque", "maquininha", "vendas", "pix", "meu", "minha", "obrigado"}
EN_MARKERS = {"what", "when", "how", "why", "does", "the", "my", "machine", "sales", "thanks"}


def strip_accents(value: str) -> str:
    return "".join(char for char in unicodedata.normalize("NFD", value) if unicodedata.category(char) != "Mn")


def normalize(value: str) -> str:
    """Lowercase and fold accents so 'antecipação' and 'antecipacao' match."""
    return strip_accents(value.lower())


def tokenize(value: str, *, keep_stopwords: bool = False) -> list[str]:
    tokens = TOKEN_RE.findall(normalize(value))
    if keep_stopwords:
        return tokens
    return [token for token in tokens if len(token) > 1 and token not in STOPWORDS]


def detect_language(value: str, fallback: str = "pt") -> str:
    tokens = set(TOKEN_RE.findall(normalize(value)))
    pt_hits = len(tokens & PT_MARKERS)
    en_hits = len(tokens & EN_MARKERS)
    if pt_hits == en_hits:
        # Accented characters are a strong signal for Portuguese.
        return "pt" if re.search(r"[ãõçáéíóúâêô]", value.lower()) else fallback
    return "pt" if pt_hits > en_hits else "en"


def parse_json_object(text: str) -> dict[str, Any] | None:
    """Parse a JSON object from model output, tolerating fences and prose around it."""
    cleaned = text.strip()
    if cleaned.startswith("```"):
        cleaned = re.sub(r"^```[a-zA-Z]*\n?", "", cleaned)
        cleaned = re.sub(r"\n?```$", "", cleaned)
    try:
        payload = json.loads(cleaned)
    except json.JSONDecodeError:
        match = re.search(r"\{.*\}", cleaned, re.DOTALL)
        if not match:
            return None
        try:
            payload = json.loads(match.group(0))
        except json.JSONDecodeError:
            return None
    return payload if isinstance(payload, dict) else None


def split_sentences(value: str) -> list[str]:
    return [part.strip() for part in SENTENCE_RE.split(value) if part.strip()]


def collapse_whitespace(value: str) -> str:
    return WHITESPACE_RE.sub(" ", value).strip()


def truncate(value: str, limit: int) -> str:
    if len(value) <= limit:
        return value
    cut = value[:limit].rsplit(" ", 1)[0]
    return f"{cut}…"


def mask_document(value: str) -> str:
    digits = re.sub(r"\D", "", value)
    if len(digits) < 4:
        return "***"
    return f"***{digits[-4:]}"


def mask_account(value: str) -> str:
    digits = re.sub(r"\D", "", value)
    if len(digits) < 2:
        return "***"
    return f"****{digits[-2:]}"
