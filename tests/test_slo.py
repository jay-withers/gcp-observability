"""Request figures and error budgets from request counts and latency buckets."""

from __future__ import annotations

from datetime import date

import pytest

from observability.model import Traffic
from observability.slo import measure

DAYS = [date(2026, 1, 1), date(2026, 1, 2)]


def test_availability_counts_only_server_errors_against_the_budget() -> None:
    traffic = Traffic({DAYS[0]: {"2xx": 900, "4xx": 99, "5xx": 1}}, [])
    figures = measure(traffic, DAYS)
    assert (figures.total, figures.errors) == (1000, 1)
    assert figures.error_rate == pytest.approx(0.001)
    # 0.5% of 1,000 may fail: one of five spent.
    assert figures.availability.budget_left == pytest.approx(0.8)
    assert figures.availability.status == "ok"
    assert figures.daily == {"2xx": [900, 0], "3xx": [0, 0], "4xx": [99, 0], "5xx": [1, 0]}


@pytest.mark.parametrize(("errors", "status"), [(4, "at risk"), (5, "budget spent")])
def test_a_budget_running_out_says_so(errors: int, status: str) -> None:
    traffic = Traffic({DAYS[0]: {"2xx": 1000 - errors, "5xx": errors}}, [])
    assert measure(traffic, DAYS).availability.status == status


def test_no_requests_is_no_data_not_a_perfect_score() -> None:
    figures = measure(Traffic({}, []), DAYS)
    assert figures.error_rate is None
    assert figures.availability.status == "no data"
    assert figures.latency.status == "no data"
    assert figures.p95_ms is None


def test_requests_outside_the_days_are_not_counted() -> None:
    assert measure(Traffic({date(2025, 1, 1): {"2xx": 5}}, []), DAYS).total == 0


def test_latency_is_read_from_the_buckets() -> None:
    # The bucket across 1,000 ms is split in proportion.
    figures = measure(Traffic({}, [(0.0, 500.0, 90), (800.0, 1200.0, 10)]), DAYS)
    assert figures.latency.ratio == pytest.approx(0.95)
    assert figures.p95_ms == pytest.approx(1000.0)


def test_the_overflow_bucket_is_slow() -> None:
    figures = measure(Traffic({}, [(0.0, 500.0, 1), (60000.0, float("inf"), 1)]), DAYS)
    assert figures.latency.ratio == pytest.approx(0.5)
    assert figures.p95_ms == 60000.0
