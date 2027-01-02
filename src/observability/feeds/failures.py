"""Failed runs on the default branches, sent to Sentry with the end of each failed job's log."""

from __future__ import annotations

import hashlib
import re
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from .. import times
from . import joblog, runs
from .github import GitHub
from .http import FeedError, Fetch, Refused, Troubles
from .runs import Run
from .sentry import Events, Limited, Unavailable

STEP = "Send failures"
# The free plan's 5,000 errors a month are shared by every app.
MOST = 30
NO_LOG = "GitHub didn't give the log"
FAILED = {"failure", "timed_out", "startup_failure"}
# A job that runs out of time is cancelled, with the step it was on.
STOPPED = FAILED | {"cancelled"}

# The calling job's name, which GitHub lists even when a failed build skips it.
_DEPLOY = re.compile(r"(^|/ )deploy(-[\w-]+)?( /|$)")


@dataclass(frozen=True)
class Failure:
    run: Run
    job: dict[str, Any] | None
    title: str
    ended: str
    deploy: bool = False


def _verb(conclusion: str) -> str:
    return "timed out" if conclusion == "timed_out" else "failed"


def _place(job: str) -> str:
    """The end of a job's name, which starts with each workflow that called it."""
    parts = job.split(" / ")
    # Two deploys in one run differ only in the part before.
    standby = len(parts) > 2 and parts[-2] == "Deploy" and parts[-3] != "deploy"
    return " / ".join(parts[-3 if standby else -2 :])


def _timed_out(
    github: GitHub, run: Run, jobs: list[dict[str, Any]], troubles: Troubles
) -> list[dict[str, Any]]:
    """The jobs that ran out of time, which GitHub calls cancelled."""
    found = []
    for job in jobs:
        if job["conclusion"] != "cancelled" or job["run_attempt"] != run.attempt:
            continue
        try:
            notes = github.annotations(run.repo, job["id"])
        except Refused:
            troubles.warn_once(
                "GitHub won't say why some jobs were cancelled, so a timeout may be missed."
            )
            continue
        if any("exceeded the maximum execution time" in note for note in notes):
            found.append(job | {"conclusion": "timed_out"})
    return found


def _of(github: GitHub, run: Run, troubles: Troubles) -> list[Failure]:
    jobs = runs.jobs(github, run)
    what = f"{run.repo}: {run.workflow}"
    failed = _timed_out(github, run, jobs, troubles)
    if run.conclusion != "cancelled":
        failed += [job for job in jobs if job["conclusion"] in FAILED]
        if not failed:
            said = _verb(run.conclusion) if jobs else "failed to start"
            return [Failure(run, None, f"{what} {said}", times.stamp(run.ended))]
    # Some repos publish an image or a tag and deploy nothing.
    deploys = run.workflow in (runs.TAG, runs.PUBLISH) and any(
        _DEPLOY.search(job["name"]) for job in jobs
    )
    return [
        Failure(
            run,
            job,
            f"{what} {_verb(job['conclusion'])} at {_place(job['name'])}",
            job["completed_at"] or times.stamp(run.ended),
            deploys and (run.workflow == runs.PUBLISH or job["name"].startswith("publish")),
        )
        for job in failed
        if job["run_attempt"] == run.attempt
    ]


def _filled(values: dict[str, str]) -> dict[str, str]:
    """Without the empty ones. Sentry drops a tag that is over 200 characters or two lines."""
    return {name: " ".join(text.split())[:200] for name, text in values.items() if text}


def _log(github: GitHub, repo: str, job: dict[str, Any], step: dict[str, Any] | None) -> str:
    try:
        response = github.log(repo, job["id"])
    except FeedError:
        return f"{NO_LOG}: no answer."
    if response.status != 200:
        return f"{NO_LOG}: HTTP {response.status}."
    return joblog.tail(response.body, step) or "The log is empty."


def _version(github: GitHub, run: Run) -> str:
    try:
        return runs.version(github, run)
    except FeedError:
        return ""


def _event(github: GitHub, failure: Failure) -> dict[str, Any]:
    run, job = failure.run, failure.job or {}
    step = next((s for s in job.get("steps", []) if s["conclusion"] in STOPPED), None)
    # Sentry drops a repeat of an ID, but only for a while.
    same = f"{run.repo}/{run.id}/{run.attempt}/{job.get('id', '')}"
    return {
        "event_id": hashlib.sha256(same.encode()).hexdigest()[:32],
        "timestamp": failure.ended,
        "platform": "other",
        "level": "error",
        "logentry": {"formatted": failure.title},
        "fingerprint": [run.repo, run.workflow, job.get("name", "")],
        "tags": _filled(
            {
                "repo": run.repo,
                "workflow": run.workflow,
                "job": job.get("name", ""),
                "step": step["name"] if step else "",
                "event": run.event,
                "attempt": str(run.attempt),
                "branch": run.branch,
                "deployment": "true" if failure.deploy else "",
                "version": _version(github, run) if failure.deploy else "",
            }
        ),
        "contexts": {
            "run": _filled(
                {
                    "url": run.url,
                    "job_url": job.get("html_url", ""),
                    "conclusion": job.get("conclusion", run.conclusion),
                    "title": run.title,
                }
            )
        }
        # Sentry blanks a whole value that mentions a token or a password, so each line is its own.
        | ({"log": {"lines": _log(github, run.repo, job, step).split("\n")}} if job else {}),
    }


def run(github: GitHub, fetch: Fetch, env: Mapping[str, str]) -> None:
    if not env.get("SENTRY_GITHUB_DSN"):
        print("::notice::SENTRY_GITHUB_DSN is not set, so failures aren't sent to Sentry.")
        return
    events = Events(fetch, env["SENTRY_GITHUB_DSN"])
    troubles = Troubles()
    since, until = runs.window(github, env["GITHUB_RUN_ID"], STEP)
    found: list[Failure] = []
    for repo, branch in runs.repos(github):
        try:
            for ended in runs.ended(github, repo, branch, since, until):
                if ended.conclusion not in STOPPED:
                    continue
                try:
                    found += _of(github, ended, troubles)
                except Refused as exc:
                    troubles.note(exc, repo)
        except FeedError as exc:
            troubles.note(exc, repo)

    found.sort(key=lambda failure: failure.ended)
    if len(found) > MOST:
        print(f"::notice::{len(found) - MOST} older failure(s) were left out: {MOST} go a run.")
        found = found[-MOST:]
    unread = 0
    for index, failure in enumerate(found):
        event = _event(github, failure)
        lines = event["contexts"].get("log", {}).get("lines", [""])
        unread += lines[0].startswith(NO_LOG)
        try:
            events.send(event)
        except Limited:
            # Waiting for it could repeat two days of failures every half hour for a month.
            left = len(found) - index
            print(f"::warning::Sentry's limit is reached, so {left} failure(s) weren't sent.")
            break
        except FeedError as exc:
            troubles.note(exc, failure.run.repo)
            if isinstance(exc, Unavailable):
                break
    if unread:
        print(f"::warning::GitHub gave no log for {unread} failed job(s).")
    troubles.settle()
