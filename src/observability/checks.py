"""The scheduled feeds' own outcomes, from the `ops-events` log."""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

from . import feed, times

# A daily run, so this long without one means one was missed.
OVERDUE = timedelta(hours=36)


@dataclass(frozen=True)
class Check:
    title: str
    status: str
    when: datetime | None = None
    detail: str = ""
    url: str = ""

    @property
    def problem(self) -> bool:
        return self.status in ("failed", "overdue", "not reporting")


def current(rows: Iterable[Mapping[str, Any]], now: datetime, cut: bool = False) -> list[Check]:
    """Each feed's newest outcome, from this repo's runs; a silent one is listed too.

    With the log `cut` short, a feed that isn't in it may only be unread.
    """
    latest: dict[str, tuple[datetime, Mapping[str, Any]]] = {}
    for row in rows:
        when = times.parse(row.get("TimeGenerated"))
        if when is None or not feed.from_this_repo(str(row.get("RunUrl", ""))):
            continue
        kind = str(row.get("Kind", ""))
        if kind not in latest or when > latest[kind][0]:
            latest[kind] = (when, row)
    checks = []
    for kind, (_, title) in feed.CHECKS.items():
        if kind not in latest:
            checks.append(Check(title, "not read" if cut else "not reporting"))
            continue
        when, row = latest[kind]
        status = "overdue" if now - when > OVERDUE else str(row.get("Status") or "unknown")
        checks.append(
            Check(title, status, when, str(row.get("Detail") or ""), str(row.get("RunUrl")))
        )
    return checks
