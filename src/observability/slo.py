"""Request figures and error budgets, from request counts and latency buckets."""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date

from .model import Traffic

WINDOW_DAYS = 28
AVAILABILITY_TARGET = 0.995
LATENCY_TARGET = 0.95
LATENCY_MS = 1000
# Less than this fraction of the budget left is "at risk".
AT_RISK = 0.25
CLASSES = ("2xx", "3xx", "4xx", "5xx")


@dataclass(frozen=True)
class Sli:
    target: float
    status: str
    ratio: float | None = None
    budget_left: float | None = None


@dataclass(frozen=True)
class Figures:
    total: int
    errors: int
    error_rate: float | None
    p95_ms: float | None
    availability: Sli
    latency: Sli
    daily: dict[str, list[int]]


def _sli(target: float, bad: float, total: int) -> Sli:
    if total == 0:
        return Sli(target, "no data")
    # Rounded, so a budget spent exactly reads 0 rather than a hair either side.
    left = round(1 - bad / ((1 - target) * total), 9)
    status = "budget spent" if left <= 0 else "at risk" if left < AT_RISK else "ok"
    return Sli(target, status, 1 - bad / total, left)


def _within(buckets: Sequence[tuple[float, float, int]], limit: float) -> float:
    """Requests no slower than `limit`, assuming they spread evenly across a bucket."""
    within = 0.0
    for lower, upper, count in buckets:
        if upper <= limit:
            within += count
        elif lower < limit and math.isfinite(upper):
            within += count * (limit - lower) / (upper - lower)
    return within


def _percentile(buckets: Sequence[tuple[float, float, int]], share: float) -> float | None:
    total = sum(count for _, _, count in buckets)
    if total == 0:
        return None
    wanted, seen = share * total, 0
    for lower, upper, count in sorted(buckets):
        if count and seen + count >= wanted:
            if not math.isfinite(upper):
                return lower
            return lower + (upper - lower) * (wanted - seen) / count
        seen += count
    return None


def measure(traffic: Traffic, days: Sequence[date]) -> Figures:
    daily = {c: [traffic.days.get(d, {}).get(c, 0) for d in days] for c in CLASSES}
    total = sum(sum(counts) for counts in daily.values())
    errors = sum(daily["5xx"])
    timed = sum(count for _, _, count in traffic.latency)
    return Figures(
        total=total,
        errors=errors,
        error_rate=errors / total if total else None,
        p95_ms=_percentile(traffic.latency, 0.95),
        availability=_sli(AVAILABILITY_TARGET, errors, total),
        latency=_sli(LATENCY_TARGET, timed - _within(traffic.latency, LATENCY_MS), timed),
        daily=daily,
    )
