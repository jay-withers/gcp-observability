"""The `vulnerabilities` feed's findings, grouped by repository, worst first."""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from . import times

# Worst first; a severity not listed ranks with `note`.
SEVERITIES = ("critical", "high", "medium", "low", "note")


@dataclass(frozen=True)
class Finding:
    repo: str
    tool: str
    severity: str
    state: str
    rule: str
    cve: str
    package: str
    fixable: bool
    location: str
    summary: str
    url: str
    created: datetime | None

    @property
    def id(self) -> str:
        return self.cve or self.rule

    @property
    def rank(self) -> int:
        known = self.severity in SEVERITIES
        return len(SEVERITIES) - 1 - SEVERITIES.index(self.severity) if known else 0

    @property
    def link(self) -> str | None:
        """Only GitHub's: a row's text must never become a link elsewhere."""
        return self.url if self.url.startswith("https://github.com/") else None

    @property
    def accepted(self) -> bool:
        return self.state == "accepted"

    @property
    def waiting(self) -> bool:
        """A Trivy CVE with no upstream fix. Secrets and misconfigurations name no CVE."""
        return self.tool == "trivy" and bool(self.cve) and not self.fixable and not self.accepted


@dataclass(frozen=True)
class RepoSecurity:
    repo: str
    open: list[Finding]
    waivers: list[Finding]
    # The sources switched off: with any, no findings isn't clean.
    off: list[str]

    @property
    def unscanned(self) -> bool:
        return len(self.off) == 2

    @property
    def gap(self) -> str:
        return f"{' and '.join(self.off)} {'are' if len(self.off) > 1 else 'is'} off"

    @property
    def actionable(self) -> list[Finding]:
        return [f for f in self.open if not f.waiting]

    @property
    def waiting(self) -> list[Finding]:
        return [f for f in self.open if f.waiting]

    def count(self, severity: str) -> int:
        return sum(f.severity == severity for f in self.actionable)

    @property
    def worst(self) -> str:
        if self.actionable:
            return self.actionable[0].severity or "unknown"
        if self.off:
            return "not scanned" if self.unscanned else "partly scanned"
        return "waiting upstream" if self.waiting else "clean"

    @property
    def order(self) -> tuple[int, int, int, int, str]:
        if self.actionable:
            tier = self.actionable[0].rank + 3
        else:
            tier = 2 if self.off else 1 if self.waiting else 0
        return (-tier, -self.count("critical"), -self.count("high"), -len(self.open), self.repo)


def _finding(row: Mapping[str, Any]) -> Finding:
    def text(name: str) -> str:
        return str(row.get(name) or "")

    return Finding(
        repo=text("Repo"),
        tool=text("Tool").lower(),
        severity=text("Severity").lower(),
        state=text("State").lower() or "open",
        rule=text("RuleId"),
        cve=text("CveId"),
        package=text("Package"),
        fixable=row.get("Fixable") is True,
        location=text("Location"),
        summary=text("Summary"),
        url=text("AlertUrl"),
        created=times.parse(row.get("CreatedAt")),
    )


def build(rows: Iterable[Mapping[str, Any]]) -> list[RepoSecurity]:
    by_repo: dict[str, list[Finding]] = {}
    for finding in map(_finding, rows):
        if finding.repo:
            by_repo.setdefault(finding.repo, []).append(finding)
    repos = []
    for repo, findings in by_repo.items():
        real = [f for f in findings if f.tool not in ("none", "off")]
        repos.append(
            RepoSecurity(
                repo,
                sorted(
                    (f for f in real if not f.accepted),
                    key=lambda f: (-f.rank, not f.fixable, f.tool, f.id),
                ),
                sorted((f for f in real if f.accepted), key=lambda f: (f.location, f.rule)),
                [f.rule for f in findings if f.tool == "off"],
            )
        )
    return sorted(repos, key=lambda r: r.order)
