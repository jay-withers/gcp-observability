"""Each successful deploy, recorded in Sentry as a release of its app."""

from __future__ import annotations

from collections.abc import Mapping
from datetime import datetime
from typing import Any

from .. import feed
from . import runs
from .github import GitHub
from .http import FeedError, Fetch, Refused, Troubles
from .sentry import Releases, Unavailable

STEP = "Record releases"
ENVIRONMENT = "dev"


def _deployed(jobs: list[dict[str, Any]]) -> dict[str, Any] | None:
    """The job that put the release live, if it went live and stayed.

    The caller's `deploy` alone: a standby is deployed by a job of another name.
    """
    named = {job["name"].removeprefix("publish / "): job for job in jobs}
    job, test = named.get("deploy / Deploy / Deploy"), named.get("deploy / Deploy / Test")
    # The job is green but its step skipped when a newer release was already live.
    went_live = job and any(
        s["name"] == "Deploy" and s["conclusion"] == "success" for s in job["steps"]
    )
    # Skipped only where there is no smoke test. A failed one means a rollback.
    stayed = not test or test["conclusion"] in ("success", "skipped")
    return job if went_live and stayed else None


def _record_one(github: GitHub, sentry: Releases, repo: str, ended: runs.Run) -> None:
    job = _deployed(runs.jobs(github, ended))
    if not job:
        return
    version = runs.version(github, ended)
    if not version:
        print(f"::warning::A deploy of {repo} has no release tag, so it isn't recorded.")
        return
    deploy = {
        "environment": ENVIRONMENT,
        "url": ended.url,
        "dateStarted": job["started_at"],
        "dateFinished": job["completed_at"],
    }
    sentry.record(repo, f"{repo}@{version}", deploy)


def _record(
    github: GitHub,
    sentry: Releases,
    troubles: Troubles,
    repo: str,
    branch: str,
    since: datetime,
    until: datetime,
) -> None:
    for ended in sorted(
        runs.ended(github, repo, branch, since, until), key=lambda ended: ended.ended
    ):
        if ended.workflow not in (runs.TAG, runs.PUBLISH):
            continue
        try:
            _record_one(github, sentry, repo, ended)
        except Refused as exc:
            troubles.note(exc, repo)


def run(github: GitHub, fetch: Fetch, env: Mapping[str, str]) -> None:
    if not env.get("SENTRY_RELEASE_TOKEN"):
        print("::notice::SENTRY_RELEASE_TOKEN is not set, so deploys aren't recorded in Sentry.")
        return
    sentry = Releases(fetch, env["SENTRY_RELEASE_TOKEN"])
    troubles = Troubles()
    since, until = runs.window(github, env["GITHUB_RUN_ID"], STEP)
    covered = feed.release_repos()
    for repo, branch in runs.repos(github):
        if repo not in covered:
            continue
        try:
            _record(github, sentry, troubles, repo, branch, since, until)
        except FeedError as exc:
            troubles.note(exc, repo)
            if isinstance(exc, Unavailable):
                break
    troubles.settle()
