"""Dependency composition shared by the HTTP app and the CLI.

Everything is created once, explicitly, and injected: no global registry and no import
side effects. Tests call `build_orchestrator` with `LLM_PROVIDER=none` and a fixture DB.
"""

from __future__ import annotations

import logging
from typing import Any

from app.agents.escalation import EscalationAgent
from app.agents.knowledge import KnowledgeAgent
from app.agents.router import RouterAgent
from app.agents.support import SupportAgent
from app.core.config import Settings
from app.core.observability import Metrics, TraceStore
from app.db import init_db
from app.guardrails.input import InputGuardrails
from app.guardrails.output import OutputGuardrails
from app.llm.client import MeteredLLM, build_llm
from app.orchestrator.pipeline import Orchestrator
from app.rag.retriever import HybridRetriever
from app.rag.store import KnowledgeIndex
from app.tools.customer import CustomerTools
from app.tools.web_search import WebSearch

logger = logging.getLogger(__name__)


def load_index(settings: Settings) -> KnowledgeIndex:
    """Load the persisted index; an empty corpus must not crash the service."""
    try:
        index = KnowledgeIndex.load(settings.index_dir)
        logger.info("knowledge index loaded", extra={"context": {"chunks": len(index.chunks)}})
        return index
    except FileNotFoundError:
        logger.error(
            "knowledge index missing; retrieval will abstain",
            extra={"context": {"index_dir": str(settings.index_dir)}},
        )
        return KnowledgeIndex.build([], dense=False)


def build_orchestrator(settings: Settings, *, conn: Any = None) -> tuple[Orchestrator, dict[str, Any]]:
    conn = conn or init_db(settings.db_path)
    index = load_index(settings)
    retriever = HybridRetriever(index, min_score=settings.rag_min_score)
    llm = MeteredLLM(build_llm(settings))
    customer_tools = CustomerTools(conn)

    router_agent = RouterAgent(llm, confidence_threshold=settings.router_confidence_threshold)
    knowledge = KnowledgeAgent(retriever, WebSearch(settings), llm, settings)
    support = SupportAgent(customer_tools, llm, settings)
    escalation = EscalationAgent(customer_tools, llm)

    metrics = Metrics()
    traces = TraceStore(settings.trace_buffer_size)
    orchestrator = Orchestrator(
        settings=settings,
        router=router_agent,
        knowledge=knowledge,
        support=support,
        escalation=escalation,
        input_guard=InputGuardrails(max_chars=settings.max_message_chars),
        output_guard=OutputGuardrails(confidence_gate=settings.router_confidence_threshold),
        metrics=metrics,
        traces=traces,
        llm_mode=llm.mode,
    )
    resources = {
        "conn": conn,
        "index": index,
        "retriever": retriever,
        "llm": llm,
        "metrics": metrics,
        "traces": traces,
    }
    return orchestrator, resources
