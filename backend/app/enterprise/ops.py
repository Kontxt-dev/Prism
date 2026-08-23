"""Enterprise ops: Prometheus metrics registry, SLOs, circuit breakers, quotas."""

from __future__ import annotations

import time
from collections import defaultdict
from dataclasses import dataclass, field
from threading import Lock
from typing import Any


@dataclass
class CircuitBreaker:
    name: str
    failure_threshold: int = 5
    reset_after_sec: float = 30.0
    failures: int = 0
    opened_at: float | None = None

    def allow(self) -> bool:
        if self.opened_at is None:
            return True
        if time.monotonic() - self.opened_at >= self.reset_after_sec:
            self.opened_at = None
            self.failures = 0
            return True
        return False

    def record_success(self) -> None:
        self.failures = 0
        self.opened_at = None

    def record_failure(self) -> None:
        self.failures += 1
        if self.failures >= self.failure_threshold:
            self.opened_at = time.monotonic()


@dataclass
class TenantQuota:
    tenant_id: str
    rpm: int = 120
    daily_token_budget: int = 2_000_000
    tokens_used_today: int = 0
    window_start: float = field(default_factory=time.monotonic)
    window_count: int = 0

    def admit(self, *, tokens: int = 0) -> bool:
        now = time.monotonic()
        if now - self.window_start >= 60:
            self.window_start = now
            self.window_count = 0
        if self.window_count >= self.rpm:
            return False
        if self.tokens_used_today + tokens > self.daily_token_budget:
            return False
        self.window_count += 1
        self.tokens_used_today += tokens
        return True


class MetricsRegistry:
    """Minimal Prometheus text exposition without external deps."""

    def __init__(self) -> None:
        self._counters: dict[str, float] = defaultdict(float)
        self._gauges: dict[str, float] = defaultdict(float)
        self._histograms: dict[str, list[float]] = defaultdict(list)
        self._lock = Lock()
        self.breakers: dict[str, CircuitBreaker] = {
            "voyage_embed": CircuitBreaker("voyage_embed"),
            "voyage_rerank": CircuitBreaker("voyage_rerank"),
            "llm": CircuitBreaker("llm"),
        }
        self.quotas: dict[str, TenantQuota] = {}

    def incr(self, name: str, value: float = 1.0, **labels: str) -> None:
        key = _metric_key(name, labels)
        with self._lock:
            self._counters[key] += value

    def gauge(self, name: str, value: float, **labels: str) -> None:
        key = _metric_key(name, labels)
        with self._lock:
            self._gauges[key] = value

    def observe(self, name: str, value: float, **labels: str) -> None:
        key = _metric_key(name, labels)
        with self._lock:
            bucket = self._histograms[key]
            bucket.append(value)
            if len(bucket) > 5000:
                del bucket[:2500]

    def render_prometheus(self) -> str:
        lines: list[str] = []
        with self._lock:
            for key, value in sorted(self._counters.items()):
                lines.append(f"{key} {value}")
            for key, value in sorted(self._gauges.items()):
                lines.append(f"{key} {value}")
            for key, samples in sorted(self._histograms.items()):
                if not samples:
                    continue
                ordered = sorted(samples)
                count = len(ordered)
                total = sum(ordered)
                p50 = ordered[int(0.50 * (count - 1))]
                p95 = ordered[int(0.95 * (count - 1))]
                base = key
                lines.append(f"{base}_count {count}")
                lines.append(f"{base}_sum {total}")
                lines.append(f"{base}_p50 {p50}")
                lines.append(f"{base}_p95 {p95}")
        return "\n".join(lines) + "\n"

    def slo_snapshot(self) -> dict[str, Any]:
        return {
            "published_index_availability_target": 0.999,
            "mixed_generation_reads_tolerated": 0,
            "citation_integrity_violations_tolerated": 0,
            "security_violations_tolerated": 0,
            "p95_simple_retrieval_ms_target": 1000,
            "circuit_breakers": {
                name: {
                    "open": breaker.opened_at is not None,
                    "failures": breaker.failures,
                }
                for name, breaker in self.breakers.items()
            },
        }


def _metric_key(name: str, labels: dict[str, str]) -> str:
    if not labels:
        return name
    inner = ",".join(f'{k}="{v}"' for k, v in sorted(labels.items()))
    return f"{name}{{{inner}}}"


_REGISTRY = MetricsRegistry()


def get_metrics_registry() -> MetricsRegistry:
    return _REGISTRY
