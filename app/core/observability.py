"""Tracing, structured logging and metrics.

One request produces one JSON log line and one trace document. The trace is the unit the
video demo inspects: it shows every agent hop, tool call and guardrail decision.
"""

from __future__ import annotations

import json
import logging
import sys
import threading
import time
from collections import OrderedDict
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

from prometheus_client import CollectorRegistry, Counter, Histogram, generate_latest


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        payload: dict[str, Any] = {
            "ts": datetime.now(UTC).isoformat(timespec="milliseconds"),
            "level": record.levelname,
            "logger": record.name,
            "event": record.getMessage(),
        }
        payload.update(getattr(record, "context", {}))
        if record.exc_info:
            payload["error"] = self.formatException(record.exc_info)
        return json.dumps(payload, ensure_ascii=False, default=str)


def configure_logging(level: str = "INFO") -> None:
    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(JsonFormatter())
    root = logging.getLogger()
    root.handlers = [handler]
    root.setLevel(level.upper())
    for noisy in ("httpx", "httpcore", "uvicorn.access"):
        logging.getLogger(noisy).setLevel("WARNING")


@dataclass
class TraceStep:
    name: str
    status: str
    duration_ms: int
    detail: dict[str, Any] = field(default_factory=dict)


class Trace:
    """Collects the execution timeline for a single request."""

    def __init__(self, request_id: str, conversation_id: str, user_hash: str) -> None:
        self.request_id = request_id
        self.conversation_id = conversation_id
        self.user_hash = user_hash
        self.started_at = datetime.now(UTC)
        self._t0 = time.perf_counter()
        self.steps: list[TraceStep] = []

    @contextmanager
    def step(self, name: str, **detail: Any) -> Iterator[dict[str, Any]]:
        """Record a timed step. Mutable detail is written back when the block exits."""
        start = time.perf_counter()
        status = "ok"
        try:
            yield detail
        except Exception as exc:
            status = "error"
            detail["error"] = f"{type(exc).__name__}: {exc}"
            raise
        finally:
            self.steps.append(
                TraceStep(
                    name=name,
                    status=status,
                    duration_ms=int((time.perf_counter() - start) * 1000),
                    detail=detail,
                )
            )

    def add(self, name: str, status: str = "ok", **detail: Any) -> None:
        self.steps.append(TraceStep(name=name, status=status, duration_ms=0, detail=detail))

    @property
    def duration_ms(self) -> int:
        return int((time.perf_counter() - self._t0) * 1000)

    def to_dict(self) -> dict[str, Any]:
        return {
            "request_id": self.request_id,
            "conversation_id": self.conversation_id,
            "user_hash": self.user_hash,
            "started_at": self.started_at.isoformat(),
            "duration_ms": self.duration_ms,
            "steps": [
                {"name": s.name, "status": s.status, "duration_ms": s.duration_ms, "detail": s.detail}
                for s in self.steps
            ],
        }


class TraceStore:
    """Bounded in-memory store. Swap for Redis/Tempo in a multi-replica deployment."""

    def __init__(self, max_entries: int = 500) -> None:
        self._data: OrderedDict[str, dict[str, Any]] = OrderedDict()
        self._max = max_entries
        self._lock = threading.Lock()

    def put(self, trace: Trace) -> None:
        with self._lock:
            self._data[trace.request_id] = trace.to_dict()
            while len(self._data) > self._max:
                self._data.popitem(last=False)

    def get(self, request_id: str) -> dict[str, Any] | None:
        with self._lock:
            return self._data.get(request_id)


class Metrics:
    """Per-application Prometheus registry so tests can create independent apps."""

    def __init__(self) -> None:
        self.registry = CollectorRegistry()
        self.requests = Counter("agent_requests_total", "Chat requests", ["route", "outcome"], registry=self.registry)
        self.latency = Histogram(
            "chat_latency_seconds",
            "End-to-end latency",
            buckets=(0.1, 0.25, 0.5, 1, 2, 4, 8, 15, 30),
            registry=self.registry,
        )
        self.agent_steps = Counter("agent_steps_total", "Agent executions", ["agent", "status"], registry=self.registry)
        self.tool_calls = Counter("tool_calls_total", "Tool executions", ["tool", "status"], registry=self.registry)
        self.guardrails = Counter(
            "guardrail_flags_total", "Guardrail flags", ["code", "severity"], registry=self.registry
        )
        self.llm_tokens = Counter("llm_tokens_total", "LLM tokens", ["model", "kind"], registry=self.registry)
        self.llm_calls = Counter("llm_calls_total", "LLM calls", ["model", "status"], registry=self.registry)
        self.escalations = Counter("escalations_total", "Human handoffs", ["reason"], registry=self.registry)

    def expose(self) -> bytes:
        return generate_latest(self.registry)
