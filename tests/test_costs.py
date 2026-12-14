"""Cost figures from the feed's rows."""

from __future__ import annotations

from datetime import date
from typing import Any

from observability import costs


def row(day: str, net: float, **changes: Any) -> dict[str, Any]:
    base = {
        "Day": day,
        "Project": "p",
        "Service": "Cloud Run",
        "Sku": "CPU",
        "Currency": "GBP",
        "Cost": net,
        "Gross": net,
    }
    return {**base, **changes}


TODAY = date(2026, 3, 12)


def test_no_rows_is_no_data_rather_than_zero() -> None:
    assert costs.summarise([], TODAY) is None
    assert costs.summarise([{"Day": "nonsense"}], TODAY) is None


def test_a_run_of_free_days_is_a_real_zero() -> None:
    view = costs.summarise([row("2026-03-11", 0.0)], TODAY)
    assert view is not None and view.total == 0.0 and view.month_to_date == 0.0


def test_the_month_is_forecast_from_the_days_that_have_data() -> None:
    # The export started on the 10th: 2 days of 2.0 each, not 12 days.
    view = costs.summarise([row("2026-03-10", 2.0), row("2026-03-11", 2.0)], TODAY)
    assert view is not None
    assert (view.month_to_date, view.data_from, view.data_through) == (
        4.0,
        date(2026, 3, 10),
        date(2026, 3, 11),
    )
    assert view.forecast == 2.0 * 31
    assert view.symbol == "£"


def test_a_month_not_yet_in_the_data_has_no_forecast() -> None:
    view = costs.summarise([row("2026-02-27", 2.0)], TODAY)
    assert view is not None and view.forecast is None and view.month_to_date is None


def test_the_range_is_the_last_30_days_of_data_compared_only_when_both_are_covered() -> None:
    short = costs.summarise([row("2026-03-11", 3.0)], TODAY)
    assert short is not None and short.delta is None
    rows = [row("2026-01-11", 1.0), row("2026-01-20", 4.0), row("2026-03-11", 3.0, Gross=5.0)]
    long = costs.summarise(rows, TODAY)
    assert long is not None
    assert (long.total, long.gross, long.delta) == (3.0, 5.0, -2.0)
    assert (long.start, long.end) == (date(2026, 2, 10), date(2026, 3, 11))


def test_spend_is_broken_down_and_the_small_ones_are_gathered() -> None:
    rows = [row("2026-03-11", float(n), Service=f"s{n}", Sku=f"k{n}") for n in range(1, 8)]
    view = costs.summarise(rows, TODAY, series_by="Service")
    assert view is not None
    assert [name for name, _ in view.series] == ["s7", "s6", "s5", "s4", costs.REST]
    assert sum(sum(values) for _, values in view.series) == view.total == 28.0
    assert [(b.label, b.value) for b in view.services][:2] == [("s7", 7.0), ("s6", 6.0)]
    assert view.services[0].width == 100.0
    assert view.projects[0].label == "p"


def test_the_newest_day_is_still_arriving_so_it_doesnt_shape_the_forecast() -> None:
    rows = [row("2026-03-09", 2.0), row("2026-03-10", 2.0), row("2026-03-11", 0.1)]
    view = costs.summarise(rows, TODAY)
    assert view is not None
    assert (view.month_to_date, view.forecast) == (4.1, 2.0 * 31)
    only_partial = costs.summarise([row("2026-03-11", 0.1)], TODAY)
    assert only_partial is not None and only_partial.forecast is None


def test_a_month_with_no_data_yet_has_no_total() -> None:
    view = costs.summarise([row("2026-02-27", 2.0)], TODAY)
    assert view is not None and view.month_to_date is None
