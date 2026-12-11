"""Rows of the `deployments` log, and which of them to believe."""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping
from typing import Any

from . import times
from .model import Deploy

OWNER = "jay-withers"
OUTCOMES = ("success", "untested", "rolled_back", "failed")
_REPO = re.compile(r"[A-Za-z0-9_-][A-Za-z0-9._-]*")


def from_run_of_its_repo(repo: str, run_url: str) -> bool:
    """Whether the URL is shaped like a run of `repo`'s own.

    The run isn't looked up, so whoever can write the log can still forge a row.
    """
    if not _REPO.fullmatch(repo):
        return False
    pattern = (
        rf"https://github\.com/{OWNER}/{re.escape(repo)}/actions/runs/[0-9]+(/attempts/[0-9]+)?"
    )
    return re.fullmatch(pattern, run_url) is not None


def trusted(rows: Iterable[Mapping[str, Any]]) -> list[Deploy]:
    """The believable rows, newest first."""
    deploys = []
    for row in rows:

        def text(name: str, default: str = "", row: Mapping[str, Any] = row) -> str:
            value = row.get(name)
            return default if value is None or value == "" else str(value)

        repo, run_url = text("Repo"), text("RunUrl")
        when = times.parse(row.get("TimeGenerated"))
        if when is None or not from_run_of_its_repo(repo, run_url):
            continue
        lead = row.get("LeadTimeSec")
        deploys.append(
            Deploy(
                when=when,
                repo=repo,
                app=text("App", repo),
                version=text("Version"),
                previous=text("PreviousVersion"),
                outcome=text("Outcome", "unknown"),
                trigger=text("Trigger", "unknown"),
                lead_seconds=float(lead) if isinstance(lead, int | float) else None,
                commit=text("CommitSha")[:7],
                run_url=run_url,
            )
        )
    return sorted(deploys, key=lambda d: d.when, reverse=True)
