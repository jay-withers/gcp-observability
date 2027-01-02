"""The read-only MCP server behind /mcp: the dashboards' views, for Claude to read."""

from __future__ import annotations

import ipaddress
import json
import re
from collections.abc import Callable, Sequence
from dataclasses import replace
from datetime import timedelta
from typing import Annotated, Any, Literal
from urllib.parse import urlsplit

from appkit.mcp import paged, record, to_json
from mcp.server.mcpserver.exceptions import ToolError
from pydantic import Field

from .. import feed
from ..checks import Check
from ..costs import Bar, CostView
from ..delivery import Change, Repair, RepoShipped, Shipped, format_length
from ..errors import Group, group
from ..model import Deploy, FeedRun, Revision, Run
from ..security import Finding, RepoSecurity
from ..settings import App, apps
from ..slo import LATENCY_MS, WINDOW_DAYS, Figures, Sli
from ..sources import Source
from . import feed_pages
from .page import ERROR_DAYS, HISTORY_DAYS, Reads
from .routes import app_spend, failing_jobs, summary

INSTRUCTIONS = (
    "Read-only access to the dashboards of the apps on Google Cloud: each app's status, "
    "deploys and Cloud Run revisions, job runs, errors, requests and SLOs, costs, security "
    "findings, what shipped and how long fixes took, and the scheduled feeds' checks. Start "
    "with apps_overview. A read that failed is an error or is named under `unread`, and "
    "never means none or zero."
)

_UNREAD = "Couldn't read the {} just now. Try again in a minute."

Limit = Annotated[int, Field(ge=1, le=200, description="How many to return from each list.")]
Offset = Annotated[int, Field(ge=0, description="How many to skip, to get later pages.")]
_DAYS = "How many days back to look, {} at most."
HistoryDays = Annotated[int, Field(ge=1, le=HISTORY_DAYS, description=_DAYS.format(HISTORY_DAYS))]
ErrorDays = Annotated[int, Field(ge=1, le=ERROR_DAYS, description=_DAYS.format(ERROR_DAYS))]
_APP = "an app's repo name, as apps_overview gives it"
OneApp = Annotated[str, Field(description=f"The app: {_APP}.")]
AnyApp = Annotated[str | None, Field(description=f"The app: {_APP}. Every app when left out.")]
Scope = Annotated[
    str, Field(description=f'"all", "platform" (the projects no app owns), or {_APP}.')
]
Repo = Annotated[
    str | None, Field(description="A repository the security feed covers. Every one when left out.")
]

# What is sent, by name: a new field or record type fails the tests until it is listed.
SENT: dict[type, tuple[str, ...]] = {
    App: ("repo", "title", "project", "service"),
    Deploy: (
        "when",
        "repo",
        "app",
        "version",
        "previous",
        "outcome",
        "trigger",
        "lead_seconds",
        "commit",
        "run_url",
    ),
    Revision: ("name", "version", "created"),
    Run: ("job", "execution", "status", "created", "seconds"),
    Group: ("project", "workload", "signature", "sample", "count", "first", "last"),
    Figures: ("total", "errors", "error_rate", "p95_ms", "availability", "latency", "daily"),
    Sli: ("target", "status", "ratio", "budget_left"),
    FeedRun: ("when", "run_url"),
    CostView: (
        "symbol",
        "month",
        "month_to_date",
        "forecast",
        "data_from",
        "data_through",
        "start",
        "end",
        "total",
        "gross",
        "delta",
        "projects",
        "services",
        "skus",
        "dates",
        "series",
    ),
    Bar: ("label", "value"),
    Check: ("title", "status", "when", "detail", "url"),
    RepoSecurity: ("repo", "worst", "off"),
    Finding: (
        "id",
        "repo",
        "tool",
        "severity",
        "state",
        "rule",
        "cve",
        "package",
        "fixable",
        "location",
        "summary",
        "created",
        "link",
    ),
    Shipped: (
        "features",
        "fixes",
        "renovate",
        "waiting",
        "weeks",
        "weekly_features",
        "weekly_fixes",
    ),
    RepoShipped: ("repo", "features", "fixes", "renovate", "pending"),
    Change: ("kind", "summary", "version", "happened", "shipped", "waiting", "link"),
    Repair: ("label", "detail", "start", "end"),
}

# What each part of an app's summary is called when it couldn't be read.
_PARTS = (("job runs", "runs"), ("error logs", "errors"), ("request metrics", "figures"))

_IPV4 = re.compile(r"(?<![\d.])(?:\d{1,3}\.){3}\d{1,3}(?!\.?\d)")
_IPV6 = re.compile(
    r"(?<!\w)(?=[:0-9A-Fa-f]*[0-9A-Fa-f])(?:[0-9A-Fa-f]{0,4}:){2,8}[0-9A-Fa-f]{0,4}(?![\w:])"
)
# What a dump of a request may carry that its sender chose or that lets someone in: under
# a quoted key or tuple, as key=value, or as a header line.
_PRIVATE = r"[\w-]*(?:agent|authorization|cookie)[\w-]*"
_QUOTED = re.compile(rf"""(b?["']{_PRIVATE}["']\s*[:,]\s*b?)(["'])(?:(?!\2)[^\\]|\\.)*\2?""", re.I)
_PAIR = re.compile(rf"""(\b(?:{_PRIVATE}|ua)=)(?:"(?:[^"\\\n]|\\.)*"?|[^\s,;&]*)""", re.I)
_HEADER = re.compile(rf"(\b(?:{_PRIVATE}|ua)[ \t]*:[ \t]*)[^\r\n]*", re.I)
# A combined access log line ends with the user agent, quoted.
_ACCESS = re.compile(r'("[A-Z]+ [^"\n]* HTTP/[\d.]+"[ \t]+\d{3}\b[^\n]*?")[^"\n]*("?[ \t]*)$', re.M)
_QUERY = re.compile(r"(?<=[\w/.-])\?[^\s\"'<>)\]]+")
# google.py's line for a request with no message, and the fields sent from an entry with none.
_REQUEST = re.compile(r"([A-Z]+ )(\S+)( → \S*)")
_NAMED = ("error", "exception", "event", "msg", "code", "status", "methodName", "serviceName")
_UNNAMED = "(an entry with no message)"


def instructions(demo: bool) -> str:
    return f"{INSTRUCTIONS} It is serving made-up demo data." if demo else INSTRUCTIONS


def tools(source: Source) -> tuple[Callable[..., str], ...]:
    """The tools, each making its page's reads from `source`."""

    def apps_overview() -> str:
        """Start here: every app on the dashboards, and how it is doing.

        For each: its status, the release that is live and any deploy that failed after
        it, the jobs failing now, error lines over 7 days, and requests over 28 days with
        the two SLOs. The other tools give each in full.
        """
        reads = Reads(source)
        reads.summaries_ahead(apps())
        rows, cut = reads.deploys()
        unread = [] if rows is not None else ["deploy events"]
        tiles = [summary(reads, app, rows) for app in apps()]
        for t in tiles:
            unread += [f"{what} of {t['app'].repo}" for what, key in _PARTS if t[key] is None]
        return _json({"apps": [_tile(t) for t in tiles], "deploys_older_unread": cut}, unread)

    def deploys(
        app: AnyApp = None,
        days: HistoryDays = HISTORY_DAYS,
        limit: Limit = 50,
        offset: Offset = 0,
    ) -> str:
        """Deploys over the last `days` days, newest first.

        Each with its release and the one it replaced, outcome, trigger, lead time, commit
        and run. Only rows from a run of the repository they name are listed.
        `older_unread` means older deploys couldn't all be read.
        """
        repo = None if app is None else _app(app).repo
        reads = Reads(source)
        rows, cut = reads.deploys()
        if rows is None:
            raise ToolError(_UNREAD.format("deploy events"))
        since = reads.now - timedelta(days=days)
        found = [d for d in rows if d.when >= since and repo in (None, d.repo)]
        return _json(paged(limit, offset, {"deploys": found}, SENT, older_unread=cut))

    def revisions(app: OneApp, limit: Limit = 20, offset: Offset = 0) -> str:
        """An app's Cloud Run revisions, newest first: name, release and when made."""
        listed = Reads(source).revisions(_app(app))
        if listed is None:
            raise ToolError(_UNREAD.format("Cloud Run revisions"))
        return _json(paged(limit, offset, {"revisions": listed}, SENT))

    def job_runs(
        app: AnyApp = None,
        days: HistoryDays = HISTORY_DAYS,
        limit: Limit = 50,
        offset: Offset = 0,
    ) -> str:
        """Cloud Run job runs over the last `days` days, newest first.

        `failing` holds each job whose latest finished run failed, with that run.
        """
        chosen = list(apps()) if app is None else [_app(app)]
        reads = Reads(source)
        since = reads.now - timedelta(days=days)
        runs: list[tuple[App, Run]] = []
        failing: list[tuple[App, Run]] = []
        unread: list[str] = []
        for each in chosen:
            found = reads.runs(each)
            if found is None:
                unread.append(f"job runs of {each.repo}")
                continue
            runs += [(each, r) for r in found if r.created >= since]
            failing += [(each, r) for r in failing_jobs(found)]
        runs.sort(key=lambda pair: pair[1].created, reverse=True)
        return _json(
            paged(limit, offset, {"runs": _of_app(runs)}, SENT, failing=_of_app(failing)),
            unread,
        )

    def errors(
        scope: Scope = "all",
        days: ErrorDays = ERROR_DAYS,
        limit: Limit = 30,
        offset: Offset = 0,
    ) -> str:
        """Kinds of error logged at ERROR or worse over the last `days` days.

        Most recently seen first, each with where, how many times, when first and last
        seen, and its newest line as `sample`. In `signature` numbers, IDs and quoted
        values are masked, so one error with many values is one kind. IP addresses and
        user agents are masked throughout. `older_unread` means only the newest lines
        could be read.
        """
        chosen = _scope(scope)
        reads = Reads(source)
        if isinstance(chosen, App):
            log = reads.errors(chosen)
        elif chosen == "platform":
            log = reads.platform_errors()
        else:
            log = reads.errors()
        if log is None:
            raise ToolError(_UNREAD.format("error logs"))
        since = reads.now - timedelta(days=days)
        lines = [replace(x, message=_sample(x.message)) for x in log["lines"] if x.when >= since]
        return _json(
            paged(
                limit,
                offset,
                {"kinds": group(lines)},
                SENT,
                lines=len(lines),
                older_unread=log["truncated"],
            )
        )

    def requests_and_slos(app: AnyApp = None) -> str:
        """Requests over the last 28 days, and the two SLOs, with what is left of each budget.

        Availability is the share answered without a 5xx; latency the share within
        `latency_ms`, read from Cloud Monitoring's buckets, so close rather than exact.
        `daily` counts requests by response class, against `days`.
        """
        chosen = list(apps()) if app is None else [_app(app)]
        reads = Reads(source)
        measured = [(each, reads.figures(each)) for each in chosen]
        return _json(
            {
                "window_days": WINDOW_DAYS,
                "latency_ms": LATENCY_MS,
                "days": reads.days,
                "apps": [{"app": each.repo, "figures": f} for each, f in measured],
            },
            [f"request metrics of {each.repo}" for each, f in measured if f is None],
        )

    def costs(scope: Scope = "all") -> str:
        """What was billed, after credits, from the cost feed's newest run.

        The month so far and its forecast; the last 30 days of data, with `delta` against
        the 30 before; spend by project, service and SKU; and spend per day as `series`,
        against `dates`. `stale` means the run is over 36 hours old.
        """
        chosen = _scope(scope)
        reads = Reads(source)
        if isinstance(chosen, App):
            spend = app_spend(reads, chosen)
        elif chosen == "platform":
            spend = feed_pages.platform_spend(reads)
        else:
            spend = reads.spend(reads.feed(feed.COSTS))
        if spend["run"] is None:
            raise ToolError(_UNREAD.format("costs"))
        said: dict[str, Any] = {"run": spend["run"], "stale": spend["stale"]}
        if chosen == "all":
            said["monthly_budget"] = spend["budget"]
        if spend["view"] is not None:
            said["costs"] = spend["view"]
        elif spend["recorded"]:
            who = chosen.repo if isinstance(chosen, App) else "the platform"
            said["no_data"] = f"No billing data: the cost feed ran and recorded nothing for {who}."
        else:
            said["no_data"] = "No billing data yet: the cost feed has recorded none in 7 days."
        return _json(said)

    def security_findings(repo: Repo = None, limit: Limit = 50, offset: Offset = 0) -> str:
        """Open code scanning and Dependabot findings, from the security feed's newest run.

        `repos` gives each repository's worst finding and counts, worst first; one with a
        source off (`off`) isn't clean. Then the findings: `to_act_on`, worst first;
        `waiting_upstream`, Trivy CVEs with no fix published yet; and `waivers`, the
        checkov checks a repository skips on purpose.
        """
        found = Reads(source).findings()
        if found["run"] is None:
            raise ToolError(_UNREAD.format("security findings"))
        if found["repos"] is None:
            no_data = "No security findings read: no complete run in 7 days."
            return _json({"run": found["run"], "no_data": no_data})
        chosen: list[RepoSecurity] = found["repos"]
        if repo is not None:
            chosen = [r for r in chosen if r.repo == repo.strip().lower()]
            if not chosen:
                covered = ", ".join(r.repo for r in found["repos"])
                raise ToolError(f"The newest run has nothing for {repo!r}. It covers {covered}.")
        findings = {
            "to_act_on": sorted((f for r in chosen for f in r.actionable), key=lambda f: -f.rank),
            "waiting_upstream": [f for r in chosen for f in r.waiting],
            "waivers": [f for r in chosen for f in r.waivers],
        }
        return _json(
            paged(
                limit,
                offset,
                findings,
                SENT,
                run=found["run"],
                stale=found["stale"],
                repos=[_counted(r) for r in chosen],
            )
        )

    def feed_checks() -> str:
        """Each scheduled feed's newest outcome, from this repository's own runs.

        A status is ok, failed, overdue (no run in 36 hours) or not reporting; not read
        when the log was cut short, so that feed may have run.
        """
        checks = Reads(source).feed_checks()
        if checks is None:
            raise ToolError(_UNREAD.format("checks"))
        return _json({"checks": checks})

    def shipped(limit: Limit = 50, offset: Offset = 0) -> str:
        """Features and fixes shipped over the last 12 weeks, from the delivery feed.

        An app's change ships when a successful deploy includes it, any other repository's
        on release; `waiting` says what one still waits for, and `summary.waiting` is null
        when there are no deploys to tell by. Renovate updates are counted, not listed.
        `summary.weeks` are Mondays, against `weekly_features` and `weekly_fixes`.
        """
        reads = Reads(source)
        rows, cut = reads.deploys()
        ship = feed_pages.shipped(reads, rows)
        if ship["run"] is None:
            raise ToolError(_UNREAD.format("delivery feed"))
        view: Shipped | None = ship["view"]
        if view is None:
            no_data = "No data: no complete run of the delivery feed in 7 days."
            return _json({"run": ship["run"], "no_data": no_data})
        changes = sorted(
            ((r.repo, c) for r in view.repos for c in r.changes),
            key=lambda pair: (pair[1].shipped is None, pair[1].shipped or pair[1].happened),
            reverse=True,
        )
        return _json(
            paged(
                limit,
                offset,
                {"changes": [{"repo": repo, **record(c, SENT)} for repo, c in changes]},
                SENT,
                run=ship["run"],
                stale=ship["stale"],
                deploys_older_unread=cut,
                summary=view,
                repos=view.repos,
            ),
            [] if rows is not None else ["deploy events"],
        )

    def time_to_fix(limit: Limit = 50, offset: Offset = 0) -> str:
        """How long problems lasted, and what is still open.

        Deploys: from an app's failed or rolled-back deploy to its next good one, over 30
        days. Vulnerabilities: how long critical and high alerts stayed open, over 90 days,
        and the ones still open to act on; `waiting_upstream` more have no fix published.
        `*_typical` is the median. `no_data` names what has nothing to tell by, and
        `deploys_older_unread` means older deploys couldn't all be read.
        """
        context = feed_pages.delivery_context(Reads(source))
        lists: dict[str, Sequence[Any]] = {}
        said: dict[str, Any] = {}
        unread: list[str] = []
        empty: list[str] = []
        broken = context["broken"]
        if not context["deploys_read"]:
            unread.append("deploy events")
        elif broken is None and context["cut"]:
            unread.append("older deploy events")
        elif broken is None:
            empty.append("deploys: none recorded in 30 days")
        else:
            lists |= {"deploys_fixed": broken.fixed, "deploys_open": broken.open}
            said["deploys_typical"] = _length(broken.typical)
        if context["deploys_read"]:
            said["deploys_older_unread"] = context["cut"]
        fixed = context["fixed"]
        if context["shipped"]["run"] is None:
            unread.append("delivery feed")
        elif fixed is None:
            empty.append("vulnerability fixes: no complete delivery feed run in 7 days")
        else:
            lists["vulnerabilities_fixed"] = fixed.fixed
            said["vulnerabilities_typical"] = _length(fixed.typical)
        still_open = context["still_open"]
        if context["security"]["run"] is None:
            unread.append("security findings")
        elif still_open is None:
            empty.append("open vulnerabilities: no complete security feed run in 7 days")
        else:
            lists["vulnerabilities_open"] = still_open[0]
            said["waiting_upstream"] = still_open[1]
        if empty:
            said["no_data"] = empty
        return _json(paged(limit, offset, lists, SENT, **said), unread)

    return (
        apps_overview,
        deploys,
        revisions,
        job_runs,
        errors,
        requests_and_slos,
        costs,
        security_findings,
        feed_checks,
        shipped,
        time_to_fix,
    )


def _json(page: dict[str, Any], unread: Sequence[str] = ()) -> str:
    """`page` as the model reads it, naming any read that failed."""
    if unread:
        page["unread"] = list(unread)
    return to_json(record(page, SENT))


def _app(name: str, *others: str) -> App:
    wanted = name.strip().lower()
    for app in apps():
        if app.repo == wanted:
            return app
    known = ", ".join([*others, *(a.repo for a in apps())])
    raise ToolError(f"There is no {name!r}. Give one of: {known}.")


def _scope(name: str) -> App | Literal["all", "platform"]:
    wanted = name.strip().lower()
    if wanted == "all":
        return "all"
    if wanted == "platform":
        return "platform"
    return _app(name, "all", "platform")


def _tile(t: dict[str, Any]) -> dict[str, Any]:
    """An app's tile on the overview, from its summary; null where a read failed."""
    errors = requests = None
    if (log := t["errors"]) is not None:
        errors = {
            "lines": len(log["lines"]),
            "kinds": len(log["groups"]),
            "older_unread": log["truncated"],
        }
    if (figures := t["figures"]) is not None:
        requests = {
            "total": figures.total,
            "error_rate": figures.error_rate,
            "availability": figures.availability,
            "latency": figures.latency,
        }
    return {
        "app": t["app"],
        "status": [label for _, label in t["badges"]],
        "live": t["live"],
        "failed_since": t["failure"],
        "failing_jobs": None if t["failing"] is None else [r.job for r in t["failing"]],
        "errors": errors,
        "requests": requests,
    }


def _of_app(runs: list[tuple[App, Run]]) -> list[dict[str, Any]]:
    return [{"app": app.repo, **record(run, SENT)} for app, run in runs]


def _counted(repo: RepoSecurity) -> dict[str, Any]:
    return {
        **record(repo, SENT),
        "to_act_on": len(repo.actionable),
        "critical": repo.count("critical"),
        "high": repo.count("high"),
        "waiting_upstream": len(repo.waiting),
        "waivers": len(repo.waivers),
    }


def _length(length: timedelta | None) -> str | None:
    return None if length is None else format_length(length)


def _sample(message: str) -> str:
    """What may be sent of an error line: anyone can get text into a log."""
    if request := _REQUEST.fullmatch(message):
        method, url, status = request.groups()
        try:
            path = _masked(urlsplit(url).path) or "/"
        except ValueError:
            path = "…"
        return f"{method}{path}{status}"
    if message.startswith("{"):
        try:
            payload = json.loads(message)
        except ValueError:
            return _UNNAMED
        named = {k: payload[k] for k in _NAMED if isinstance(payload.get(k), str | int | float)}
        return _masked(json.dumps(named)) if named else _UNNAMED
    return _masked(message)


def _masked(text: str) -> str:
    """`text` without addresses, user agents, credentials or query strings."""

    def ipv4(match: re.Match[str]) -> str:
        return "…" if all(int(part) <= 255 for part in match.group().split(".")) else match.group()

    def ipv6(match: re.Match[str]) -> str:
        found = match.group()
        # A label before it, as in `addr:2001:db8::1`, may itself be hex.
        for at in [0, *(i + 1 for i, c in enumerate(found) if c == ":")]:
            try:
                ipaddress.IPv6Address(found[at:])
            except ValueError:
                continue
            return f"{found[:at]}…"
        return found

    text = _IPV6.sub(ipv6, _IPV4.sub(ipv4, text))
    text = _QUOTED.sub(lambda match: f"{match.group(1)}{match.group(2)}…{match.group(2)}", text)
    text = _HEADER.sub(r"\1…", _PAIR.sub(r"\1…", text))
    text = _ACCESS.sub(r"\1…\2", text)
    return _QUERY.sub("?…", text)
