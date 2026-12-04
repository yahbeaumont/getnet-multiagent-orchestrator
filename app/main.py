"""Application factory.

Run with `uvicorn app.main:create_app --factory` (or `python -m app.cli serve`). There is
no module-level app on purpose: importing the package never opens a database or loads an
index, which keeps tests fast and side-effect free.
"""

from __future__ import annotations

import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.api.routes import router as api_router
from app.bootstrap import build_orchestrator
from app.core.config import Settings, get_settings
from app.core.observability import configure_logging
from app.core.security import RateLimiter

logger = logging.getLogger(__name__)

VERSION = "1.0.0"


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or get_settings()
    configure_logging(settings.log_level)
    orchestrator, resources = build_orchestrator(settings)

    @asynccontextmanager
    async def lifespan(app: FastAPI):  # pragma: no cover - startup/shutdown glue
        logger.info(
            "service started",
            extra={"context": {"env": settings.environment, "mode": orchestrator.llm_mode}},
        )
        yield
        app.state.conn.close()
        logger.info("service stopped")

    app = FastAPI(
        title="Getnet Multi-Agent Support Orchestrator",
        version=VERSION,
        description=(
            "Router, Knowledge (RAG), Customer Support and Escalation agents behind one "
            "auditable endpoint. See README.md for the architecture and the message flow."
        ),
        lifespan=lifespan,
        # We ship our own tracing (TraceStore) and Prometheus metrics. FastAPI's native
        # OpenTelemetry bridge is opt-in and can conflict with global OTel providers.
        telemetry={"tracing": False, "metrics": False, "logs": False},
    )
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins,
        allow_methods=["GET", "POST"],
        allow_headers=["*"],
    )
    app.state.orchestrator = orchestrator
    app.state.conn = resources["conn"]
    app.state.index = resources["index"]
    app.state.retriever = resources["retriever"]
    app.state.metrics = resources["metrics"]
    app.state.traces = resources["traces"]
    app.state.rate_limiter = RateLimiter(settings.rate_limit_per_minute)
    app.state.version = VERSION
    app.state.settings = settings
    app.include_router(api_router)
    return app
