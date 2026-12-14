"""What the sources return and the pages show."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime
from typing import Any


@dataclass(frozen=True)
class Deploy:
    when: datetime
    repo: str
    app: str
    version: str
    previous: str
    outcome: str
    trigger: str
    lead_seconds: float | None
    commit: str
    run_url: str


@dataclass(frozen=True)
class DeployLog:
    """`deployments` payloads, newest first; `truncated` when older ones weren't read."""

    rows: list[dict[str, Any]]
    truncated: bool


@dataclass(frozen=True)
class Revision:
    name: str
    version: str
    created: datetime


@dataclass(frozen=True)
class Run:
    """One execution of a Cloud Run job; `seconds` is None while it is going."""

    job: str
    execution: str
    status: str
    created: datetime
    seconds: float | None


@dataclass(frozen=True)
class ErrorLine:
    when: datetime
    project: str
    workload: str
    message: str


@dataclass(frozen=True)
class ErrorLog:
    lines: list[ErrorLine]
    truncated: bool


@dataclass(frozen=True)
class Traffic:
    """Requests per day by response class, and latency as (lower ms, upper ms, count)."""

    days: dict[date, dict[str, int]]
    latency: list[tuple[float, float, int]]


@dataclass(frozen=True)
class FeedRun:
    """A feed's newest whole run; `when` is None when there is none, which is no data."""

    rows: list[dict[str, Any]]
    when: datetime | None
    run_url: str


@dataclass(frozen=True)
class OpsLog:
    """`ops-events` payloads, newest first; `truncated` when older ones weren't read."""

    rows: list[dict[str, Any]]
    truncated: bool
