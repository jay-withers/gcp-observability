"""Cost figures from the `costs` feed: what was billed, after credits."""

from __future__ import annotations

import calendar
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Any

DAYS = 30
SERIES = 5
BARS = 10
REST = "everything else"
_SYMBOLS = {"GBP": "£", "USD": "$", "EUR": "€"}


@dataclass(frozen=True)
class Cost:
    day: date
    project: str
    service: str
    sku: str
    currency: str
    net: float
    gross: float


@dataclass(frozen=True)
class Bar:
    label: str
    value: float
    width: float


@dataclass(frozen=True)
class CostView:
    """`delta` is against the range before, and None when the data doesn't reach back so far."""

    symbol: str
    month: str
    month_to_date: float | None
    forecast: float | None
    data_from: date
    data_through: date
    start: date
    end: date
    total: float
    gross: float
    delta: float | None
    projects: list[Bar]
    services: list[Bar]
    skus: list[Bar]
    dates: list[date]
    series: list[tuple[str, list[float]]]


def parse(rows: Iterable[Mapping[str, Any]]) -> list[Cost]:
    costs = []
    for row in rows:
        try:
            costs.append(
                Cost(
                    date.fromisoformat(str(row["Day"])),
                    str(row.get("Project") or "(no project)"),
                    str(row.get("Service") or "(none)"),
                    str(row.get("Sku") or "(none)"),
                    str(row.get("Currency") or ""),
                    float(row["Cost"]),
                    float(row.get("Gross", row["Cost"])),
                )
            )
        except (KeyError, TypeError, ValueError):
            continue
    return costs


def _totals(costs: Iterable[Cost], key: Callable[[Cost], str]) -> list[tuple[str, float]]:
    totals: dict[str, float] = {}
    for cost in costs:
        totals[key(cost)] = totals.get(key(cost), 0.0) + cost.net
    return sorted(totals.items(), key=lambda item: (-item[1], item[0]))


def _bars(costs: list[Cost], key: Callable[[Cost], str]) -> list[Bar]:
    ranked = _totals(costs, key)
    if len(ranked) > BARS:
        ranked = [*ranked[: BARS - 1], (REST, sum(v for _, v in ranked[BARS - 1 :]))]
    top = max((v for _, v in ranked), default=0.0)
    return [Bar(label, value, 100 * value / top) for label, value in ranked if value > 0]


def summarise(
    rows: Iterable[Mapping[str, Any]],
    today: date,
    *,
    series_by: str = "Project",
    keep: Callable[[str], bool] = lambda project: True,
    titles: Mapping[str, str] | None = None,
) -> CostView | None:
    """None when there is no data, which is never zero.

    `keep` picks the projects; the dates covered are still those of all the data.
    """
    every = parse(rows)
    costs = [c for c in every if keep(c.project)]
    if not costs:
        return None
    first, newest = min(c.day for c in every), max(c.day for c in every)
    end = min(newest, today)
    start = end - timedelta(days=DAYS - 1)
    month_start = today.replace(day=1)
    month_to_date = None
    if month_start <= end:
        month_to_date = sum(c.net for c in costs if month_start <= c.day <= end)
    forecast = None
    # The newest day is still arriving. Days that have data, not days gone: the export lags.
    complete, since = end - timedelta(days=1), max(month_start, first)
    if since <= complete:
        spent = sum(c.net for c in costs if since <= c.day <= complete)
        days = calendar.monthrange(today.year, today.month)[1]
        forecast = spent / ((complete - since).days + 1) * days
    ranged = [c for c in costs if start <= c.day <= end]
    total = sum(c.net for c in ranged)
    delta = None
    prior = start - timedelta(days=DAYS)
    if first <= prior:
        delta = total - sum(c.net for c in costs if prior <= c.day < start)

    def project(cost: Cost) -> str:
        return (titles or {}).get(cost.project, cost.project)

    def series_key(cost: Cost) -> str:
        return project(cost) if series_by == "Project" else cost.service

    ranked = [name for name, _ in _totals(ranged, series_key)]
    names = ranked if len(ranked) <= SERIES else [*ranked[: SERIES - 1], REST]
    dates = [start + timedelta(days=n) for n in range(DAYS)]
    series = {name: [0.0] * DAYS for name in names}
    for cost in ranged:
        name = series_key(cost)
        series[name if name in series else REST][(cost.day - start).days] += cost.net

    return CostView(
        symbol=_SYMBOLS.get(costs[0].currency, f"{costs[0].currency} "),
        month=today.strftime("%B"),
        month_to_date=month_to_date,
        forecast=forecast,
        data_from=first,
        data_through=end,
        start=start,
        end=end,
        total=total,
        gross=sum(c.gross for c in ranged),
        delta=delta,
        projects=_bars(ranged, project),
        services=_bars(ranged, lambda c: c.service),
        skus=_bars(ranged, lambda c: f"{c.sku} · {c.service}"),
        dates=dates,
        series=[(name, [round(v, 4) for v in values]) for name, values in series.items()],
    )
