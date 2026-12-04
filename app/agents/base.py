"""Shared agent contracts.

Agents receive an `AgentContext` (immutable request data plus a scratch pad for evidence)
and return an `AgentResult`. The orchestrator merges results; agents never write the HTTP
response themselves, which keeps them unit-testable.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from app.core.text import truncate


@dataclass
class Citation:
    chunk_id: str
    title: str
    url: str
    section: str = ""
    source: str = "knowledge_base"

    def to_dict(self) -> dict[str, str]:
        return {
            "chunk_id": self.chunk_id,
            "title": self.title,
            "url": self.url,
            "section": self.section,
            "source": self.source,
        }


@dataclass
class ToolCallRecord:
    tool: str
    status: str
    latency_ms: int
    summary: str = ""
    arguments: dict[str, Any] = field(default_factory=dict)
    error: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "tool": self.tool,
            "status": self.status,
            "latency_ms": self.latency_ms,
            "summary": truncate(self.summary, 240),
            "arguments": self.arguments,
            "error": self.error,
        }


@dataclass
class Handoff:
    required: bool = False
    ticket_id: str | None = None
    queue: str | None = None
    sla: str | None = None
    summary: str = ""
    reason: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "required": self.required,
            "ticket_id": self.ticket_id,
            "queue": self.queue,
            "sla": self.sla,
            "summary": truncate(self.summary, 600),
            "reason": self.reason,
        }


@dataclass
class AgentResult:
    agent: str
    answer: str = ""
    confidence: float = 0.0
    citations: list[Citation] = field(default_factory=list)
    tool_calls: list[ToolCallRecord] = field(default_factory=list)
    handoff: Handoff | None = None
    abstained: bool = False
    notes: dict[str, Any] = field(default_factory=dict)


@dataclass
class AgentContext:
    request_id: str
    conversation_id: str
    user_id: str
    message: str
    language: str = "pt"
    route: str = "knowledge"
    plan: list[str] = field(default_factory=list)
    scratch: dict[str, Any] = field(default_factory=dict)


@dataclass
class RouterDecision:
    intent: str
    plan: list[str]
    confidence: float
    language: str
    rationale: str
    mode: str = "llm"
