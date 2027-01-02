"""The workflow runs that ended since the last look, across every repo."""

from __future__ import annotations

import re
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import PurePosixPath
from typing import Any
from urllib.parse import urlencode

from .. import feed, times
from ..deploys import OWNER
from .github import API, GitHub
from .http import Refused

WORKFLOW = "schedule-sentry.yml"
# cd-tag releases and publishes a merge, and cd-publish does one tag by hand, as its title says.
TAG, PUBLISH = "cd-tag", "cd-publish"
_RELEASE = re.compile(r"v\d+(\.\d+){1,2}([.-][\w.-]+)?", re.ASCII)
# The furthest back a run looks when the ones before it failed or never started.
LOOKBACK = timedelta(hours=48)
# GitHub lists runs by when they were first created, so a re-run of an older one is missed.
CREATED = timedelta(days=7)
FIRST = timedelta(hours=2)
# GitHub's lists can lag, so what has only just ended is left for the next run.
SETTLE = timedelta(minutes=2)
# GitHub's limit on the runs a filtered list returns.
LISTED = 1000
# A change that isn't on the default branch yet.
_PROPOSED = {"pull_request", "pull_request_target", "merge_group"}


def _at(when: str) -> datetime:
    return datetime.fromisoformat(when)


@dataclass(frozen=True)
class Run:
    """One attempt of a run."""

    repo: str
    id: int
    attempt: int
    workflow: str
    event: str
    branch: str
    conclusion: str
    title: str
    sha: str
    url: str
    ended: datetime


def _own(repo: str, run: dict[str, Any]) -> bool:
    """Whether the run is the repo's, as a fork's branch can have the same name."""
    return (run["head_repository"] or {}).get("full_name") == f"{OWNER}/{repo}"


def repos(github: GitHub) -> list[tuple[str, str]]:
    """Each repo that is watched, with its default branch."""
    parked = feed.parked_repos()
    return [
        (repo["name"], repo["default_branch"])
        for repo in github.pages(f"{API}/users/{OWNER}/repos?type=owner&per_page=100")
        if repo["visibility"] == "public"
        and not (repo["archived"] or repo["fork"] or repo["name"] in parked)
    ]


def _worked(github: GitHub, run: dict[str, Any], step: str) -> bool:
    if run["conclusion"] != "failure":
        return bool(run["conclusion"] == "success")
    found = github.json(feed.REPO, f"actions/runs/{run['id']}/jobs")["jobs"]
    return any(
        s["name"] == step and s["conclusion"] == "success" for job in found for s in job["steps"]
    )


def window(github: GitHub, run_id: str, step: str) -> tuple[datetime, datetime]:
    """When `step` last stopped looking, and when this run stops.

    Each run takes up exactly where the last one whose `step` worked left off, so a run that
    ended is seen once, and one seen by a failed run is seen again.
    """
    mine = _at(github.json(feed.REPO, f"actions/runs/{run_id}")["run_started_at"])
    listed = github.json(feed.REPO, f"actions/workflows/{WORKFLOW}/runs?branch=main&per_page=100")[
        "workflow_runs"
    ]
    before = sorted(
        (
            (_at(r["run_started_at"]), r)
            for r in listed
            if r["status"] == "completed"
            and r["event"] in ("schedule", "workflow_dispatch")
            and _own(feed.REPO, r)
        ),
        key=lambda pair: pair[0],
        reverse=True,
    )
    oldest = mine - LOOKBACK
    since = mine - FIRST
    for started, run in before:
        if started >= mine:
            continue
        since = started - FIRST
        if started < oldest or _worked(github, run, step):
            since = started
            break
    if since < oldest:
        print(f"::warning::Anything that ended before {times.stamp(oldest)} is left out.")
        since = oldest
    return since - SETTLE, mine - SETTLE


def _run(repo: str, found: dict[str, Any]) -> Run:
    return Run(
        repo=repo,
        id=found["id"],
        attempt=found["run_attempt"],
        # Not `name`, which is the run's own title when the workflow sets a run-name.
        workflow=PurePosixPath(found["path"].partition("@")[0]).stem,
        event=found["event"],
        branch=found["head_branch"],
        conclusion=found["conclusion"],
        title=found["display_title"],
        sha=found["head_sha"],
        url=f"{found['html_url']}/attempts/{found['run_attempt']}",
        ended=_at(found["updated_at"]),
    )


def _attempts(
    github: GitHub, repo: str, latest: dict[str, Any], since: datetime
) -> Iterator[dict[str, Any]]:
    """The latest attempt, and any earlier one that may have ended since."""
    attempt = latest
    yield attempt
    for number in range(latest["run_attempt"] - 1, 0, -1):
        if _at(attempt["run_started_at"]) <= since:
            return
        try:
            attempt = github.json(repo, f"actions/runs/{latest['id']}/attempts/{number}")
        except Refused as exc:
            print(f"::warning::{exc}")
            return
        yield attempt


def ended(github: GitHub, repo: str, branch: str, since: datetime, until: datetime) -> list[Run]:
    """The runs of the repo's own workflows on `branch` that ended in the window."""
    query = urlencode(
        {"branch": branch, "created": f">={times.stamp(until - CREATED)}", "per_page": 100}
    )
    listed = github.pages(github.url(repo, f"actions/runs?{query}"), key="workflow_runs")
    if len(listed) >= LISTED:
        raise Refused(f"{repo} has more runs than GitHub lists")
    return [
        _run(repo, attempt)
        for latest in listed
        if latest["path"].startswith(".github/workflows/")
        and latest["event"] not in _PROPOSED
        # GitHub emails its owner about the feed's own failures, which would use up the allowance.
        and (repo, latest["path"]) != (feed.REPO, f".github/workflows/{WORKFLOW}")
        and latest["head_branch"] == branch
        and _own(repo, latest)
        for attempt in _attempts(github, repo, latest, since)
        if attempt["status"] == "completed" and since < _at(attempt["updated_at"]) <= until
    ]


def jobs(github: GitHub, run: Run) -> list[dict[str, Any]]:
    return github.pages(
        github.url(run.repo, f"actions/runs/{run.id}/attempts/{run.attempt}/jobs?per_page=100"),
        key="jobs",
    )


def version(github: GitHub, run: Run) -> str:
    """The release a run of cd-publish or cd-tag was for, or "" when it can't be told."""
    if run.workflow == PUBLISH:
        return run.title if _RELEASE.fullmatch(run.title) else ""
    for tag in github.pages(github.url(run.repo, "tags?per_page=100")):
        if tag["commit"]["sha"] == run.sha and _RELEASE.fullmatch(tag["name"]):
            return str(tag["name"])
    return ""
