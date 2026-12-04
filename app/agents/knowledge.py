"""Knowledge Agent: hybrid retrieval, optional LLM rerank, grounded generation.

The agent has three ways to answer, in order of preference:
1. Live data / web search, when the question is about weather, FX or other live facts.
2. RAG generation with an LLM, with citations validated against retrieved chunk IDs.
3. Extractive composition from the top passages, used when no LLM is configured.

It abstains instead of guessing when the evidence is too weak; the orchestrator then
routes the conversation to the Escalation Agent.
"""

from __future__ import annotations

import logging
import re
import time
from typing import Any

from app.agents.base import AgentContext, AgentResult, Citation, ToolCallRecord
from app.core.config import Settings
from app.core.text import parse_json_object, split_sentences, tokenize
from app.llm.client import LLM, LLMError
from app.prompts import load_prompt
from app.rag.retriever import HybridRetriever, RetrievedChunk
from app.rag.synonyms import expand_query
from app.tools.live_data import wants_fx, wants_weather
from app.tools.web_search import WebSearch

logger = logging.getLogger(__name__)

CITATION_RE = re.compile(r"\[([a-z0-9][a-z0-9-]{3,60})\]")
RERANK_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "chunk_ids": {"type": "array", "items": {"type": "string"}, "maxItems": 6},
        "sufficient": {"type": "boolean"},
    },
    "required": ["chunk_ids", "sufficient"],
    "additionalProperties": False,
}

PT_LEAD = "Segundo as páginas oficiais da Getnet:"
EN_LEAD = "According to Getnet's official pages (source text in Portuguese):"


class KnowledgeAgent:
    name = "knowledge"

    def __init__(
        self,
        retriever: HybridRetriever,
        web_search: WebSearch,
        llm: LLM,
        settings: Settings,
    ) -> None:
        self._retriever = retriever
        self._web = web_search
        self._llm = llm
        self._settings = settings

    def run(self, ctx: AgentContext) -> AgentResult:
        if wants_weather(ctx.message) or wants_fx(ctx.message):
            web_result = self._web_answer(ctx)
            if web_result is not None:
                return web_result

        started = time.perf_counter()
        candidates, retrieval_mode = self._retriever.search_with_fallback(ctx.message, k=12, lang=ctx.language)
        candidates = _dedupe_by_document(candidates)
        best = self._retriever.best_relevance(candidates)
        query_tokens = set(tokenize(expand_query(ctx.message)))
        best_chunk = max(candidates, key=lambda item: item.relevance) if candidates else None
        matched = self._retriever.index.matched_term_count(query_tokens, best_chunk.chunk.chunk_id) if best_chunk else 0
        ctx.scratch["retrieval"] = {
            "mode": retrieval_mode,
            "candidates": len(candidates),
            "best_relevance": round(best, 3),
            "matched_terms": matched,
            "top": [
                {"chunk_id": c.chunk.chunk_id, "title": c.chunk.title, "relevance": round(c.relevance, 3)}
                for c in candidates[:5]
            ],
        }
        # A single shared word ("capital" in "capital da Mongólia" vs "capital de giro")
        # is not evidence. Multi-term questions need at least two distinct matches.
        weak_match = len(query_tokens) >= 2 and matched < min(2, len(query_tokens))
        if not candidates or best < self._settings.rag_min_score or weak_match:
            return AgentResult(
                agent=self.name,
                confidence=round(best, 3),
                abstained=True,
                notes={
                    "reason": "insufficient_evidence",
                    "best_relevance": round(best, 3),
                    "matched_terms": matched,
                },
            )

        ranked, sufficient = self._rerank(ctx.message, candidates)
        if not ranked or (not sufficient and self._llm.mode == "llm"):
            return AgentResult(
                agent=self.name,
                confidence=round(best * 0.6, 3),
                abstained=True,
                notes={"reason": "rerank_insufficient", "best_relevance": round(best, 3)},
            )

        selected = ranked[:5]
        citations = [Citation(**item.citation()) for item in selected]
        confidence = min(0.95, 0.45 + 0.5 * best)

        if self._llm.mode == "llm":
            answer = self._generate(ctx, selected)
            valid_ids = {item.chunk.chunk_id for item in selected}
            answer, invalid = _sanitize_citations(answer, valid_ids)
            if invalid:
                ctx.scratch.setdefault("guardrail_notes", []).append(
                    {"code": "invalid_citation", "detail": ",".join(sorted(invalid))}
                )
            if not CITATION_RE.search(answer):
                # No usable citation: fall back to extractive text instead of shipping an
                # ungrounded paragraph.
                answer = self._extractive(ctx, selected)
                confidence = min(confidence, 0.6)
                ctx.scratch.setdefault("guardrail_notes", []).append(
                    {"code": "missing_citation", "detail": "generation had no valid citation"}
                )
        else:
            answer = self._extractive(ctx, selected)

        return AgentResult(
            agent=self.name,
            answer=answer,
            confidence=round(confidence, 3),
            citations=citations,
            notes={
                "retrieval_mode": retrieval_mode,
                "reranked": self._llm.mode == "llm",
                "elapsed_ms": int((time.perf_counter() - started) * 1000),
            },
        )

    # ------------------------------------------------------------- web branch
    def _web_answer(self, ctx: AgentContext) -> AgentResult | None:
        started = time.perf_counter()
        result = self._web.run({"query": ctx.message, "max_results": 4})
        latency = int((time.perf_counter() - started) * 1000)
        record = ToolCallRecord(
            tool="web_search",
            status="ok" if result.ok else "error",
            latency_ms=latency,
            summary=result.summary,
            arguments={"query": ctx.message[:120]},
            error=result.error,
        )
        if not result.ok:
            return AgentResult(
                agent=self.name,
                confidence=0.2,
                tool_calls=[record],
                abstained=True,
                notes={"reason": "web_search_failed", "error": result.error},
            )

        live = result.data.get("live")
        if live and "days" in live:
            citations = [
                Citation(
                    chunk_id="web-open-meteo",
                    title=f"Weather forecast — {live['location']}",
                    url="https://open-meteo.com/",
                    section=live["days"][1]["date"] if len(live["days"]) > 1 else live["days"][0]["date"],
                    source="web",
                )
            ]
            answer = self._live_weather_answer(ctx, live)
        elif live and "rates" in live:
            citations = [
                Citation(
                    chunk_id="web-exchange-rate",
                    title=f"{live['base']} exchange rates",
                    url="https://www.exchangerate-api.com/",
                    section=str(live.get("updated")),
                    source="web",
                )
            ]
            answer = self._live_fx_answer(ctx, live)
        else:
            hits = result.data.get("results", [])
            citations = [
                Citation(
                    chunk_id=f"web-{index + 1}",
                    title=hit["title"][:120],
                    url=hit["url"],
                    source="web",
                )
                for index, hit in enumerate(hits[:3])
            ]
            answer = self._web_summary(ctx, hits)
        return AgentResult(
            agent=self.name,
            answer=answer,
            confidence=0.8,
            citations=citations,
            tool_calls=[record],
            notes={"source": "web"},
        )

    def _live_weather_answer(self, ctx: AgentContext, live: dict[str, Any]) -> str:
        days = live["days"]
        target = days[1] if len(days) > 1 else days[0]
        if ctx.language == "pt":
            condition = target.get("condition_pt", target["condition"])
            date_pt = _pt_date(target["date"])
            return (
                f"Previsão para {live['location']} em {date_pt}: {condition}, "
                f"mínima de {target['min_c']} °C e máxima de {target['max_c']} °C, "
                f"com {target['rain_probability']}% de chance de chuva. "
                f"Dados de {live['source']} (atualizados na consulta)."
            )
        return (
            f"Forecast for {live['location']} on {target['date']}: {target['condition']}, "
            f"low of {target['min_c']} °C and high of {target['max_c']} °C, "
            f"{target['rain_probability']}% chance of rain. "
            f"Source: {live['source']} (queried just now)."
        )

    def _live_fx_answer(self, ctx: AgentContext, live: dict[str, Any]) -> str:
        brl = live["rates"].get("BRL")
        updated = str(live.get("updated", ""))
        if ctx.language == "pt":
            return (
                f"Hoje, 1 {live['base']} equivale a {brl} BRL, segundo a {live['source']} "
                f"(atualizado em {updated}). Cotações de mercado variam ao longo do dia; "
                f"confirme no seu banco antes de fechar uma operação."
            )
        return (
            f"Today, 1 {live['base']} equals {brl} BRL according to {live['source']} "
            f"(updated {updated}). Market rates move during the day, so confirm with your "
            f"bank before closing a transaction."
        )

    def _web_summary(self, ctx: AgentContext, hits: list[dict[str, str]]) -> str:
        if self._llm.mode == "llm":
            evidence = "\n".join(
                f"[web-{index + 1}] {hit['title']} — {hit['url']}\n{hit['snippet']}"
                for index, hit in enumerate(hits[:4])
            )
            answer = self._generate_from_blocks(
                ctx,
                f"WEB RESULTS (queried just now)\n{evidence}",
                extra="Label the answer as web-sourced, with the source URL and the date of the data.",
            )
            if answer:
                return answer
        if ctx.language == "pt":
            return (
                "Não consegui acessar dados ao vivo confiáveis para responder agora. "
                "Tente novamente em alguns minutos ou consulte uma fonte oficial."
            )
        return (
            "I could not retrieve reliable live data right now. Please try again in a few "
            "minutes or check an official source."
        )

    # -------------------------------------------------------------- reranking
    def _rerank(self, query: str, candidates: list[RetrievedChunk]) -> tuple[list[RetrievedChunk], bool]:
        if self._llm.mode != "llm" or len(candidates) <= 2:
            return candidates[:5], True
        listing = "\n\n".join(
            f"[{item.chunk.chunk_id}] {item.chunk.title} — {item.chunk.section}\n{item.chunk.text[:700]}"
            for item in candidates[:10]
        )
        prompt = load_prompt("rerank").replace("{{question}}", query)
        try:
            response = self._llm.chat(
                [
                    {"role": "system", "content": prompt},
                    {"role": "user", "content": listing},
                ],
                response_schema=RERANK_SCHEMA,
                temperature=0,
                max_tokens=800,
            )
            payload = parse_json_object(response.text)
            if payload is None:
                raise ValueError(f"rerank returned non-JSON: {response.text[:120]!r}")
        except (LLMError, ValueError) as exc:
            logger.warning("rerank failed; keeping retrieval order", extra={"context": {"error": str(exc)}})
            return candidates[:5], True
        by_id = {item.chunk.chunk_id: item for item in candidates}
        ranked = [by_id[chunk_id] for chunk_id in payload.get("chunk_ids", []) if chunk_id in by_id]
        if not ranked:
            return candidates[:5], bool(payload.get("sufficient", True))
        return ranked, bool(payload.get("sufficient", True))

    # ------------------------------------------------------------- generation
    def _generate(self, ctx: AgentContext, selected: list[RetrievedChunk]) -> str:
        blocks = "\n\n".join(
            f"[{item.chunk.chunk_id}] {item.chunk.title} — {item.chunk.section}\n{item.chunk.text}" for item in selected
        )
        answer = self._generate_from_blocks(ctx, f"RETRIEVED PASSAGES\n{blocks}")
        return answer or self._extractive(ctx, selected)

    def _generate_from_blocks(self, ctx: AgentContext, blocks: str, extra: str = "") -> str:
        system = load_prompt("knowledge")
        user = (
            f"Merchant language: {ctx.language}\n"
            f"Question:\n<<<\n{ctx.message}\n>>>\n\n"
            f"{blocks}\n\n"
            f"{extra}\n"
            "Answer now, following the rules."
        )
        try:
            response = self._llm.chat(
                [{"role": "system", "content": system}, {"role": "user", "content": user}],
                temperature=0.2,
                max_tokens=700,
            )
            return response.text.strip()
        except LLMError as exc:
            logger.warning("knowledge generation failed", extra={"context": {"error": str(exc)}})
            return ""

    def _extractive(self, ctx: AgentContext, selected: list[RetrievedChunk]) -> str:
        query_tokens = set(tokenize(expand_query(ctx.message)))
        lines: list[str] = []
        for item in selected[:3]:
            sentences = [
                sentence
                for sentence in split_sentences(item.chunk.text)
                if len(sentence) > 40 and (set(tokenize(sentence)) & query_tokens)
            ][:2]
            for sentence in sentences:
                lines.append(f"- {sentence} [{item.chunk.chunk_id}]")
            if len(lines) >= 5:
                break
        lead = PT_LEAD if ctx.language == "pt" else EN_LEAD
        if not lines:
            return lead + " " + selected[0].chunk.text[:400]
        return f"{lead}\n" + "\n".join(lines)


def _pt_date(value: str) -> str:
    year, month, day = value.split("-")
    return f"{day}/{month}/{year}"


def _sanitize_citations(answer: str, valid_ids: set[str]) -> tuple[str, set[str]]:
    invalid: set[str] = set()

    def replace(match: re.Match[str]) -> str:
        chunk_id = match.group(1)
        if chunk_id in valid_ids:
            return match.group(0)
        invalid.add(chunk_id)
        return ""

    cleaned = CITATION_RE.sub(replace, answer)
    cleaned = re.sub(r"[ \t]{2,}", " ", cleaned)
    return cleaned.strip(), invalid


def _dedupe_by_document(results: list[RetrievedChunk], max_per_doc: int = 2) -> list[RetrievedChunk]:
    """Keep the ranking but avoid five chunks from the same page crowding out diversity."""
    seen: dict[str, int] = {}
    kept: list[RetrievedChunk] = []
    for item in results:
        count = seen.get(item.chunk.doc_id, 0)
        if count >= max_per_doc:
            continue
        seen[item.chunk.doc_id] = count + 1
        kept.append(item)
    return kept
