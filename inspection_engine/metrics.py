"""Performance measurement and batch summaries. Token usage is never estimated."""
from __future__ import annotations

import math
import statistics
import time
from typing import Any, Iterable

from .abby_client import AbbyResponse, TokenUsage
from .exceptions import AbbyError
from .schemas import Metrics, PerceptionResult, ProcessingStatus

TOKEN_FIELDS = ("input_tokens", "output_tokens", "cached_tokens", "reasoning_tokens", "total_tokens")


class Stopwatch:
    def __init__(self) -> None:
        self.elapsed = 0.0
        self._start = 0.0

    def __enter__(self) -> "Stopwatch":
        self._start = time.perf_counter()
        return self

    def __exit__(self, *exc: object) -> None:
        self.elapsed = time.perf_counter() - self._start


class MetricsRecorder:
    """Accumulates actual measurements for one inspection."""

    def __init__(self) -> None:
        self.metrics = Metrics()
        self._usages: list[TokenUsage | None] = []
        self._start = time.perf_counter()

    def set(self, name: str, seconds: float) -> None:
        setattr(self.metrics, name, round(seconds, 6))

    def add(self, name: str, seconds: float) -> None:
        current = getattr(self.metrics, name) or 0.0
        setattr(self.metrics, name, round(current + seconds, 6))

    def record_response(self, response: AbbyResponse, verification: bool = False) -> None:
        self.metrics.api_requests += response.attempts
        self.metrics.successful_api_requests += 1
        self.metrics.failed_api_requests += max(0, response.attempts - 1)
        self.metrics.retries += response.retries
        if verification:
            self.metrics.verification_calls += 1
        self._usages.extend([None] * max(0, response.attempts - 1))
        self._usages.append(response.usage)

    def record_error(self, exc: Exception, verification: bool = False) -> None:
        if isinstance(exc, AbbyError):
            self.metrics.api_requests += exc.attempts
            self.metrics.failed_api_requests += exc.attempts
            self.metrics.retries += exc.retries
            if exc.attempts:
                self._usages.extend([None] * exc.attempts)
        if verification:
            self.metrics.verification_calls += 1

    def finalize(self) -> Metrics:
        m = self.metrics
        reported = [u for u in self._usages if u is not None and u.reported]
        for name in TOKEN_FIELDS:
            values = [getattr(u, name) for u in reported if getattr(u, name) is not None]
            setattr(m, name, sum(values) if values else None)
            m.token_usage_coverage[name] = len(values)
        if not self._usages or not reported:
            m.token_usage_source = "unavailable"
        elif all(m.token_usage_coverage[name] == len(self._usages)
                 for name in ("input_tokens", "output_tokens", "total_tokens")):
            m.token_usage_source = "provider_reported"
        else:
            m.token_usage_source = "partially_reported"
        m.total_s = round(time.perf_counter() - self._start, 6)
        return m


def percentile(values: list[float], pct: float) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    k = (len(ordered) - 1) * pct / 100.0
    lo, hi = math.floor(k), math.ceil(k)
    if lo == hi:
        return ordered[int(k)]
    return ordered[lo] + (ordered[hi] - ordered[lo]) * (k - lo)


def _r(v: float | None) -> float | None:
    return round(v, 4) if v is not None else None


def summarize_batch(results: Iterable[PerceptionResult], wall_time_s: float | None = None) -> dict[str, Any]:
    results = list(results)
    latencies = [r.metrics.total_s for r in results if r.metrics.total_s is not None]
    n = len(results)
    summary: dict[str, Any] = {
        "total_images": n,
        "completed": sum(r.status == ProcessingStatus.COMPLETE for r in results),
        "needs_review": sum(r.status == ProcessingStatus.NEEDS_REVIEW for r in results),
        "failed": sum(r.status == ProcessingStatus.ERROR for r in results),
        "wall_time_s": _r(wall_time_s),
        "average_latency_s": _r(statistics.mean(latencies)) if latencies else None,
        "median_latency_s": _r(statistics.median(latencies)) if latencies else None,
        "p95_latency_s": _r(percentile(latencies, 95)) if len(latencies) >= 20 else None,
        "p95_note": None if len(latencies) >= 20 else "p95 reported only for 20+ images",
        "first_image_latency_s": _r(latencies[0]) if latencies else None,
        "warm_average_latency_s": _r(statistics.mean(latencies[1:])) if len(latencies) >= 3 else None,
        "average_api_requests_per_image": _r(statistics.mean([r.metrics.api_requests for r in results])) if n else None,
        "total_retries": sum(r.metrics.retries for r in results),
    }
    for name in TOKEN_FIELDS:
        values = [getattr(r.metrics, name) for r in results if getattr(r.metrics, name) is not None]
        summary[f"total_{name}"] = sum(values) if values else None
    sources = {r.metrics.token_usage_source for r in results}
    summary["token_usage_source"] = (
        "provider_reported" if sources == {"provider_reported"}
        else "unavailable" if sources <= {"unavailable"} else "partially_reported"
    )
    return summary
