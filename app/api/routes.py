"""HTTP routes. All business logic lives behind `Orchestrator.handle`."""

from __future__ import annotations

import logging

from fastapi import APIRouter, HTTPException, Request, Response, status
from fastapi.responses import PlainTextResponse

from app.api.schemas import (
    ChatRequest,
    ChatResponse,
    HealthResponse,
    ReadyResponse,
    TraceResponse,
)
from app.core.security import user_hash

logger = logging.getLogger(__name__)

router = APIRouter()


@router.get("/healthz", response_model=HealthResponse, tags=["ops"])
def healthz(request: Request) -> HealthResponse:
    state = request.app.state
    return HealthResponse(
        status="ok",
        version=state.version,
        llm_mode=state.orchestrator.llm_mode,  # single source of truth for the mode badge
    )


@router.get("/readyz", response_model=ReadyResponse, tags=["ops"])
def readyz(request: Request, response: Response) -> ReadyResponse:
    state = request.app.state
    stats = state.index.stats()
    database = "ok"
    try:
        state.conn.execute("SELECT 1").fetchone()
    except Exception:  # pragma: no cover - only on a corrupted file
        database = "error"
    ready = stats.chunks > 0 and database == "ok"
    if not ready:
        response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE
    return ReadyResponse(
        status="ready" if ready else "degraded",
        chunks=stats.chunks,
        documents=stats.documents,
        database=database,
        llm_mode=state.orchestrator.llm_mode,
    )


@router.post("/v1/chat", response_model=ChatResponse, tags=["chat"])
def chat(payload: ChatRequest, request: Request, response: Response) -> ChatResponse:
    state = request.app.state
    key = user_hash(payload.user_id)
    if not state.rate_limiter.allow(key):
        retry_after = state.rate_limiter.retry_after_seconds()
        response.headers["Retry-After"] = str(retry_after)
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="rate limit exceeded, retry later",
            headers={"Retry-After": str(retry_after)},
        )
    result = state.orchestrator.handle(
        message=payload.message,
        user_id=payload.user_id,
        conversation_id=payload.conversation_id,
        locale=payload.locale,
    )
    return ChatResponse(**result.__dict__)


@router.get("/v1/traces/{request_id}", response_model=TraceResponse, tags=["ops"])
def get_trace(request_id: str, request: Request) -> TraceResponse:
    trace = request.app.state.traces.get(request_id)
    if trace is None:
        raise HTTPException(status_code=404, detail="trace not found (buffer is in-memory)")
    return TraceResponse(trace=trace)


@router.get("/metrics", tags=["ops"])
def metrics(request: Request) -> PlainTextResponse:
    return PlainTextResponse(
        request.app.state.metrics.expose().decode("utf-8"),
        media_type="text/plain; version=0.0.4",
    )
