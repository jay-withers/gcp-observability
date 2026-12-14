"""What each covered repo shipped, and the serious vulnerabilities it fixed, over 90 days.

A released commit that changes nothing in an app's image has no Version: cd-tag
publishes only when its paths change, so it may never be deployed.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from datetime import datetime, timedelta
from typing import Any
from urllib.parse import urlencode

from .. import times
from ..deploys import OWNER
from .github import GitHub

DAYS = 90
_SEMVER = re.compile(r"v?(\d+)\.(\d+)\.(\d+)")
# cd-tag's `changes` job: git diff --quiet "$prev_tag"..HEAD -- <paths>; then
_PATHS = re.compile(r"git diff --quiet .*\.\.HEAD -- ([^;\n]*);")
_CONVENTIONAL = re.compile(r"(?P<type>feat|fix)(\((?P<scope>[^)]*)\))?!?:")


def _row(repo: str, kind: str, **values: Any) -> dict[str, Any]:
    row: dict[str, Any] = {
        "Repo": repo,
        "Kind": kind,
        "Summary": "",
        "Severity": "",
        "Version": "",
        "StartedAt": None,
        "HappenedAt": None,
        "ReleasedAt": None,
        "Url": "",
    }
    return {**row, **values}


def _image_commits(github: GitHub, repo: str, since: str) -> set[str] | None:
    """The commits that changed what the image is built from; None when all of them count."""
    workflow = github.text(repo, ".github/workflows/cd-tag.yml")
    found = _PATHS.search(workflow or "")
    if not found:
        return None
    shas: set[str] = set()
    for path in found[1].split():
        query = urlencode({"path": path.rstrip("/"), "since": since, "per_page": 100})
        shas |= {c["sha"] for c in github.pages(github.url(repo, f"commits?{query}"))}
    return shas


def _changes(github: GitHub, repo: str, since: str) -> list[dict[str, Any]]:
    query = urlencode({"since": since, "per_page": 100})
    commits = github.pages(github.url(repo, f"commits?{query}"))
    tags: dict[str, list[str]] = {}
    for tag in github.pages(github.url(repo, "tags?per_page=100")):
        tags.setdefault(tag["commit"]["sha"], []).append(tag["name"])
    built = _image_commits(github, repo, since)

    rows = []
    release: tuple[tuple[int, ...], str, str] | None = None
    # Newest first, so the lowest tag so far is the first release holding the commit.
    for commit in commits:
        detail = commit["commit"]
        at = detail["committer"]["date"]
        for name in tags.get(commit["sha"], []):
            if version := _SEMVER.fullmatch(name):
                found = (tuple(map(int, version.groups())), name, at)
                release = min(release, found) if release else found
        title = detail["message"].partition("\n")[0]
        author = f"{detail['author']['name']} <{detail['author']['email']}>"
        if re.search("renovate", author, re.IGNORECASE):
            kind = "renovate"
        else:
            typed = _CONVENTIONAL.match(title)
            if not typed or (typed["scope"] or "").startswith("deps"):
                continue
            kind = typed["type"]
        pull = re.search(r"\(#(\d+)\)$", title)
        base = f"https://github.com/{OWNER}/{repo}"
        versioned = release and (built is None or commit["sha"] in built)
        rows.append(
            _row(
                repo,
                kind,
                Summary=title,
                HappenedAt=at,
                ReleasedAt=release[2] if release else None,
                Version=release[1] if release and versioned else "",
                Url=f"{base}/pull/{pull[1]}" if pull else f"{base}/commit/{commit['sha']}",
            )
        )
    return rows


def _periods(alerts: list[dict[str, Any]]) -> list[list[dict[str, Any]]]:
    """One vulnerability's alerts, split into the stretches it was open for."""
    periods: list[list[dict[str, Any]]] = []
    for alert in sorted(alerts, key=lambda a: a["created_at"]):
        # An alert joins the last stretch if it opened before that one was all fixed,
        # which a stretch with an open alert never is.
        if periods and (
            any(a["state"] == "open" for a in periods[-1])
            or alert["created_at"] <= max(a["fixed_at"] for a in periods[-1])
        ):
            periods[-1].append(alert)
        else:
            periods.append([alert])
    return periods


def _fixed(github: GitHub, repo: str, since: str) -> list[dict[str, Any]]:
    # One severity at a time: unfiltered, years of fixed alerts come back.
    found = [
        (a["tool"]["name"], a["rule"]["id"], a["rule"]["security_severity_level"], a)
        for severity in ("critical", "high")
        for a in github.alerts(repo, "code-scanning", f"severity={severity}") or []
    ]
    found += [
        (
            "dependabot",
            a["security_advisory"].get("cve_id") or a["security_advisory"]["ghsa_id"],
            a["security_advisory"]["severity"],
            a,
        )
        for a in github.alerts(repo, "dependabot", "state=open,fixed&severity=critical,high") or []
    ]
    groups: dict[tuple[str, str], list[dict[str, Any]]] = {}
    for tool, rule, severity, alert in found:
        # A dismissed alert was never fixed, and is not open either.
        if alert["state"] in ("open", "fixed"):
            groups.setdefault((tool, rule), []).append({**alert, "severity": severity})
    rows = []
    for (_, rule), alerts in sorted(groups.items()):
        for period in _periods(alerts):
            if any(a["state"] == "open" for a in period):
                continue
            last = max(period, key=lambda a: a["fixed_at"])
            if last["fixed_at"] < since:
                continue
            critical = any(a["severity"] == "critical" for a in period)
            rows.append(
                _row(
                    repo,
                    "vuln-fixed",
                    Summary=rule,
                    Severity="critical" if critical else "high",
                    StartedAt=min(a["created_at"] for a in period),
                    HappenedAt=last["fixed_at"],
                    Url=last["html_url"],
                )
            )
    return rows


def read(github: GitHub, repos: Sequence[str], now: datetime) -> list[dict[str, Any]]:
    since = times.stamp(now - timedelta(days=DAYS))
    return [
        row
        for repo in repos
        for row in (*_changes(github, repo, since), *_fixed(github, repo, since))
    ]
