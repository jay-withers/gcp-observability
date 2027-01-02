"""`python -m observability.feeds <command>`, which the schedule workflows run.

`configured`, `costs`, `vulnerabilities`, `delivery`, `outcome <check>`, `failures` or
`releases`. Their logs
and summaries are public, so they carry counts and never a finding or an amount.
"""

from __future__ import annotations

import os
import sys
import traceback
from collections.abc import Mapping, Sequence
from datetime import UTC, datetime

from .. import feed
from . import costs, delivery, failures, releases, vulnerabilities
from .github import GitHub
from .http import FeedError, Fetch, fetch
from .logs import Writer

# Each one's own step of schedule-sentry, with its own secret.
SENTRY = {"failures": failures.run, "releases": releases.run}


def _append(env: Mapping[str, str], name: str, line: str) -> None:
    if path := env.get(name):
        with open(path, "a") as out:
            out.write(line + "\n")


def _configured(env: Mapping[str, str]) -> None:
    """Which parts of a feed job can run: what is missing is a notice, not a failure."""
    events = all(
        env.get(name)
        for name in (
            "GCP_EVENTS_PROJECT",
            "GCP_WORKLOAD_IDENTITY_PROVIDER",
            "GCP_SERVICE_ACCOUNT",
        )
    )
    if not events:
        print(
            "::notice::GCP_EVENTS_PROJECT or the GCP_* sign-in variables are not set on the "
            "environment, so this feed is skipped."
        )
    app = bool(env.get("APP_ID") and env.get("APP_KEY"))
    if env.get("NEEDS_APP") and not app:
        print(
            "::notice::SECURITY_FEED_APP_ID or SECURITY_FEED_APP_KEY is not set, "
            "so this feed is skipped."
        )
    for name, value in (
        ("events", str(events).lower()),
        ("app", str(app).lower()),
        ("repos", ",".join(feed.covered_repos())),
    ):
        _append(env, "GITHUB_OUTPUT", f"{name}={value}")


def _outcome(check: str, env: Mapping[str, str], writer: Writer) -> None:
    if env.get("JOB_STATUS") != "success":
        status, detail = "failed", "The run failed: see it."
    elif env.get("READ_OUTCOME") == "skipped":
        status, detail = "skipped", "No GitHub App is configured for this feed."
    elif env.get("READ_NOTE") == "no data":
        status, detail = "no data", "The billing export has no table yet."
    else:
        status, detail = "ok", "Read and recorded."
    writer.write(
        feed.OPS,
        [{"Kind": check, "Name": feed.CHECKS[check][0], "Status": status, "Detail": detail}],
    )


def _run(command: Sequence[str], env: Mapping[str, str], fetch: Fetch) -> None:
    if command[0] == "configured":
        _configured(env)
        return
    if command[0] in SENTRY:
        SENTRY[command[0]](GitHub(fetch, env["GH_TOKEN"]), fetch, env)
        return
    project, token = env["GCP_EVENTS_PROJECT"], env["GOOGLE_ACCESS_TOKEN"]
    writer = Writer(fetch, token, project, env["RUN_URL"])
    if command[0] == "outcome":
        _outcome(command[1], env, writer)
        return
    if command[0] == feed.COSTS:
        rows = costs.read(fetch, token, project)
        if rows is None:
            said = "The billing export has no export table yet, so no costs were recorded."
            print(f"::notice::{said}")
            _append(env, "GITHUB_OUTPUT", "status=no data")
            _append(env, "GITHUB_STEP_SUMMARY", said)
            return
    else:
        github, repos = GitHub(fetch, env["GH_TOKEN"]), feed.covered_repos()
        if command[0] == feed.VULNERABILITIES:
            rows = vulnerabilities.read(github, repos)
        elif command[0] == feed.DELIVERY:
            rows = delivery.read(github, repos, datetime.now(UTC))
        else:
            raise FeedError("unknown command")
    writer.snapshot(command[0], rows)
    _append(env, "GITHUB_STEP_SUMMARY", f"Recorded {len(rows)} row(s) in the `{command[0]}` log.")


def main(
    argv: Sequence[str] | None = None,
    env: Mapping[str, str] | None = None,
    fetch: Fetch = fetch,
) -> int:
    command = sys.argv[1:] if argv is None else argv
    try:
        _run(command, os.environ if env is None else env, fetch)
    except FeedError as exc:
        print(f"::error::{exc}")
        return 1
    except Exception as exc:
        # Where, not what: an exception's message can quote the data it choked on.
        print(f"::error::{type(exc).__name__} in the feed.")
        print("".join(traceback.format_tb(exc.__traceback__)), file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
