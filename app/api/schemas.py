"""HTTP contract. Mirrors specs/contracts/openapi.yaml; tests keep both in sync."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field


class ChatRequest(BaseModel):
    message: str = Field(min_length=1, max_length=2000, examples=["Quanto vou receber das vendas de ontem?"])
    user_id: str = Field(
        min_length=1,
        max_length=64,
        pattern=r"^[A-Za-z0-9_.-]+$",
        examples=["cliente1988"],
    )
    conversation_id: str | None = Field(default=None, max_length=64)
    locale: str | None = Field(default=None, max_length=16, examples=["pt-BR"])


class CitationModel(BaseModel):
    chunk_id: str
    title: str
    url: str
    section: str = ""
    source: str = "knowledge_base"


class ToolCallModel(BaseModel):
    tool: str
    status: str
    latency_ms: int
    summary: str = ""
    arguments: dict[str, Any] = Field(default_factory=dict)
    error: str | None = None


class GuardrailFlagModel(BaseModel):
    code: str
    severity: str
    detail: str = ""


class GuardrailsModel(BaseModel):
    blocked: bool
    flags: list[GuardrailFlagModel] = Field(default_factory=list)


class HandoffModel(BaseModel):
    required: bool
    ticket_id: str | None = None
    queue: str | None = None
    sla: str | None = None
    summary: str = ""
    reason: str = ""


class UsageModel(BaseModel):
    prompt_tokens: int = 0
    completion_tokens: int = 0
    llm_calls: int = 0
    mode: Literal["llm", "extractive"] = "extractive"


class ChatResponse(BaseModel):
    request_id: str
    conversation_id: str
    answer: str
    agent_path: list[str]
    route: str = ""
    confidence: float = Field(ge=0, le=1)
    citations: list[CitationModel] = Field(default_factory=list)
    tool_calls: list[ToolCallModel] = Field(default_factory=list)
    guardrails: GuardrailsModel
    handoff: HandoffModel | None = None
    usage: UsageModel
    latency_ms: int
    trace_url: str
    mode: str = "extractive"


class HealthResponse(BaseModel):
    status: str
    version: str
    llm_mode: str


class ReadyResponse(BaseModel):
    status: str
    chunks: int
    documents: int
    database: str
    llm_mode: str


class TraceResponse(BaseModel):
    trace: dict[str, Any]
