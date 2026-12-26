"""What shipped, from the `delivery` feed and the deploys, and how long problems took to fix."""

from __future__ import annotations

import re
import statistics
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

from . import times
from .model import Deploy
from .security import RepoSecurity
from .settings import apps

WEEKS = 12
# What the estate's log bucket keeps, so how far back the deploys go.
DEPLOY_DAYS = 30
FIX_DAYS = 90
_VERSION = re.compile(r"v?(\d{1,9})\.(\d{1,9})\.(\d{1,9})")
_GOOD = ("success", "untested")
_HOUR, _DAY = timedelta(hours=1), timedelta(days=1)
DEPLOY_BUCKETS = (("<1h", _HOUR), ("1-4h", 4 * _HOUR), ("4-24h", _DAY), ("1-3d", 3 * _DAY))
VULNERABILITY_BUCKETS = (
    ("<1d", _DAY),
    ("1-7d", 7 * _DAY),
    ("7-14d", 14 * _DAY),
    ("14-30d", 30 * _DAY),
)


@dataclass(frozen=True)
class Change:
    """`shipped` is None while it is waiting, and `waiting` says for what."""

    summary: str
    kind: str
    version: str
    url: str
    happened: datetime
    shipped: datetime | None
    waiting: str = ""

    @property
    def link(self) -> str | None:
        """Only GitHub's: a row's text must never become a link elsewhere."""
        return self.url if self.url.startswith("https://github.com/") else None


@dataclass(frozen=True)
class RepoShipped:
    repo: str
    changes: list[Change]
    renovate: int

    def count(self, kind: str) -> int:
        return sum(c.kind == kind and c.shipped is not None for c in self.changes)

    @property
    def features(self) -> int:
        return self.count("feat")

    @property
    def fixes(self) -> int:
        return self.count("fix")

    @property
    def pending(self) -> int:
        return sum(c.shipped is None for c in self.changes)


@dataclass(frozen=True)
class Shipped:
    """`waiting` is None when there are no deploys to tell by."""

    repos: list[RepoShipped]
    renovate: int
    waiting: int | None
    weeks: list[datetime]
    weekly_features: list[int]
    weekly_fixes: list[int]

    @property
    def features(self) -> int:
        return sum(self.weekly_features)

    @property
    def fixes(self) -> int:
        return sum(self.weekly_fixes)


@dataclass(frozen=True)
class Repair:
    """Something that broke and when it was mended; `end` is None while it is still open."""

    label: str
    detail: str
    start: datetime
    end: datetime | None
    url: str

    def length(self, now: datetime) -> timedelta:
        return (self.end or now) - self.start


@dataclass(frozen=True)
class Repairs:
    fixed: list[Repair]
    open: list[Repair]
    typical: timedelta | None
    buckets: list[tuple[str, int]]


def format_length(length: timedelta) -> str:
    return f"{length.days} days" if length >= 2 * _DAY else times.duration(length.total_seconds())


def _version(tag: str) -> tuple[int, ...] | None:
    found = _VERSION.fullmatch(tag)
    return tuple(map(int, found.groups())) if found else None


def _ship(
    row: Mapping[str, Any], deploys: list[Deploy] | None, now: datetime
) -> tuple[datetime | None, str]:
    """When a change went live: with the first good deploy at or above its version.

    `deploys` are one app's, oldest first; None for anything that ships on release.
    """
    released = times.parse(row.get("ReleasedAt"))
    if released is None:
        return None, "not released yet" if deploys is None else "not live yet"
    version = _version(str(row.get("Version") or ""))
    if deploys is None or version is None:
        return released, ""
    if deploys:
        if released < deploys[0].when and _was_live(version, deploys):
            return released, ""
    elif released < now - timedelta(days=DEPLOY_DAYS):
        return released, ""
    for deploy in deploys:
        live = _version(deploy.version)
        if deploy.outcome in _GOOD and live and live >= version:
            return deploy.when, ""
    return None, "not live yet"


def _was_live(version: tuple[int, ...], deploys: list[Deploy]) -> bool:
    """Whether a release older than every deploy had gone out before the first of them."""
    # A failed deploy's version never went live, so only a good one, or what one replaced, tells.
    for deploy in deploys:
        if before := _version(deploy.previous):
            return version <= before
        if deploy.outcome in _GOOD:
            first = _version(deploy.version)
            return first is None or version < first
    return False


def shipped(
    rows: Iterable[Mapping[str, Any]], deploys: Sequence[Deploy] | None, now: datetime
) -> Shipped:
    today = now.replace(hour=0, minute=0, second=0, microsecond=0)
    first = today - timedelta(days=today.weekday(), weeks=WEEKS - 1)
    names = {a.repo for a in apps()}
    changes: dict[str, list[Change]] = {}
    for row in rows:
        kind, repo = str(row.get("Kind")), str(row.get("Repo") or "")
        happened = times.parse(row.get("HappenedAt"))
        if kind not in ("feat", "fix", "renovate") or happened is None:
            continue
        mine = None
        if deploys is not None and repo in names:
            mine = sorted((d for d in deploys if d.repo == repo), key=lambda d: d.when)
        at, waiting = _ship(row, mine, now)
        if at is not None and at < first:
            continue
        change = Change(
            str(row.get("Summary") or ""),
            kind,
            str(row.get("Version") or ""),
            str(row.get("Url") or ""),
            happened,
            at,
            waiting,
        )
        changes.setdefault(repo, []).append(change)

    repos = []
    for repo, found in changes.items():
        listed = sorted(
            (c for c in found if c.kind != "renovate"),
            key=lambda c: (c.shipped is None, c.shipped or c.happened),
            reverse=True,
        )
        renovate = sum(c.kind == "renovate" and c.shipped is not None for c in found)
        if listed or renovate:
            repos.append(RepoShipped(repo, listed, renovate))

    def weekly(kind: str) -> list[int]:
        counts = [0] * WEEKS
        for repo in repos:
            for change in repo.changes:
                if change.kind == kind and change.shipped is not None:
                    counts[min((change.shipped - first).days // 7, WEEKS - 1)] += 1
        return counts

    return Shipped(
        sorted(repos, key=lambda r: (-len(r.changes), r.repo)),
        sum(r.renovate for r in repos),
        None if deploys is None else sum(r.pending for r in repos),
        [first + timedelta(weeks=n) for n in range(WEEKS)],
        weekly("feat"),
        weekly("fix"),
    )


def _repairs(repairs: list[Repair], buckets: Sequence[tuple[str, timedelta]]) -> Repairs:
    timed = sorted(
        ((r.end - r.start, r) for r in repairs if r.end is not None),
        key=lambda pair: pair[0],
        reverse=True,
    )
    lengths = [length for length, _ in timed]
    labels = [label for label, _ in buckets] + [f"{buckets[-1][0].split('-')[-1]}+"]
    counts = [0] * len(labels)
    for length in lengths:
        counts[sum(length >= under for _, under in buckets)] += 1
    return Repairs(
        [r for _, r in timed],
        sorted((r for r in repairs if r.end is None), key=lambda r: r.start),
        timedelta(seconds=statistics.median(x.total_seconds() for x in lengths))
        if lengths
        else None,
        list(zip(labels, counts, strict=True)),
    )


def deploy_repairs(deploys: Sequence[Deploy]) -> Repairs:
    """An app's failures in a row are one incident, mended by its next good deploy."""
    repairs = []
    for app in apps():
        broken: Repair | None = None
        for deploy in sorted((d for d in deploys if d.repo == app.repo), key=lambda d: d.when):
            if deploy.outcome in ("failed", "rolled_back"):
                detail = f"{deploy.version} {deploy.outcome.replace('_', ' ')}"
                broken = broken or Repair(app.title, detail, deploy.when, None, deploy.run_url)
            elif deploy.outcome in _GOOD and broken:
                repairs.append(
                    Repair(broken.label, broken.detail, broken.start, deploy.when, broken.url)
                )
                broken = None
        if broken:
            repairs.append(broken)
    return _repairs(repairs, DEPLOY_BUCKETS)


def vulnerability_repairs(rows: Iterable[Mapping[str, Any]]) -> Repairs:
    repairs = []
    for row in rows:
        start, end = times.parse(row.get("StartedAt")), times.parse(row.get("HappenedAt"))
        if row.get("Kind") == "vuln-fixed" and start and end:
            repairs.append(
                Repair(
                    str(row.get("Repo") or ""),
                    f"{row.get('Summary')} {row.get('Severity')}",
                    start,
                    end,
                    str(row.get("Url") or ""),
                )
            )
    return _repairs(repairs, VULNERABILITY_BUCKETS)


def still_open(repos: Sequence[RepoSecurity], now: datetime) -> tuple[list[Repair], int]:
    """The open critical and high findings to act on, and how many more wait on upstream."""
    found: dict[tuple[str, str, str], Repair] = {}
    waiting: set[tuple[str, str, str]] = set()
    for repo in repos:
        for finding in repo.open:
            if finding.severity not in ("critical", "high"):
                continue
            key = (finding.repo, finding.tool, finding.id)
            if finding.waiting:
                waiting.add(key)
                continue
            start = finding.created or now
            if key not in found or start < found[key].start:
                detail = f"{finding.id} {finding.severity}"
                found[key] = Repair(finding.repo, detail, start, None, finding.link or "")
    return sorted(found.values(), key=lambda r: r.start), len(waiting)
