"""OpenTelemetry GenAI spans for retrieval/embedding/generation.

When OTEL_EXPORTER_OTLP_ENDPOINT is unset, spans are no-ops that still emit
structured logs so local personal mode needs no collector.
"""

from __future__ import annotations

import time
from contextlib import contextmanager
from typing import Any, Iterator

from app.config import settings
from app.core.logging import get_logger

logger = get_logger(__name__)

_tracer = None


def _get_tracer():
    global _tracer
    if _tracer is not None:
        return _tracer
    if not getattr(settings, "opentelemetry_enabled", False):
        _tracer = False
        return _tracer
    try:
        from opentelemetry import trace

        _tracer = trace.get_tracer(
            getattr(settings, "opentelemetry_service_name", "prism-backend")
        )
        return _tracer
    except Exception:
        _tracer = False
        return _tracer


@contextmanager
def span(name: str, **attributes: Any) -> Iterator[None]:
    """Record a retrieval/LLM span. Never attach source text or secrets."""
    safe = {k: v for k, v in attributes.items() if k not in {"text", "code", "secret", "api_key"}}
    started = time.perf_counter()
    tracer = _get_tracer()
    if tracer:
        with tracer.start_as_current_span(name) as otel_span:
            for key, value in safe.items():
                try:
                    otel_span.set_attribute(f"gen_ai.{key}", value if not isinstance(value, (dict, list)) else str(value)[:200])
                except Exception:
                    continue
            try:
                yield
            finally:
                elapsed_ms = int((time.perf_counter() - started) * 1000)
                otel_span.set_attribute("gen_ai.duration_ms", elapsed_ms)
        return
    try:
        yield
    finally:
        elapsed_ms = int((time.perf_counter() - started) * 1000)
        logger.info(
            "otel.span",
            span=name,
            elapsed_ms=elapsed_ms,
            **{k: v for k, v in safe.items() if not isinstance(v, (dict, list))},
        )
