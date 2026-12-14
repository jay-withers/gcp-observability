"""Made-up data, for local work with no Google Cloud."""

from __future__ import annotations

import random
from datetime import datetime, timedelta
from typing import Any

from . import feed, times
from .deploys import OWNER
from .model import DeployLog, ErrorLine, ErrorLog, FeedRun, OpsLog, Revision, Run, Traffic
from .settings import App, apps

_JOBS = {"health": ("health-insight", "health-garmin", "health-backup")}
_SERVICES = (("Cloud Run", "CPU time"), ("Cloud Logging", "Log storage"), ("BigQuery", "Analysis"))
_RUN = f"https://github.com/{OWNER}/{feed.REPO}/actions/runs/1"


class DemoSource:
    """The same shapes on every load: a seeded generator, relative to now."""

    def __init__(self, now: Any) -> None:
        self._now = now

    def deploys(self, since: datetime) -> DeployLog:
        rng, now, rows = random.Random(1), self._now(), []  # noqa: S311
        for app in apps():
            for number in range(8, 0, -1):
                when = now - timedelta(days=(8 - number) * 3, hours=rng.randint(1, 20))
                rows.append(
                    {
                        "TimeGenerated": times.stamp(when),
                        "Repo": app.repo,
                        "App": app.repo,
                        "Version": f"v0.{number}.0",
                        "PreviousVersion": f"v0.{number - 1}.0",
                        "Outcome": "rolled_back" if number == 4 else "success",
                        "Trigger": rng.choice(["renovate", "manual"]),
                        "CommitSha": f"{rng.getrandbits(40):010x}",
                        "RunUrl": f"https://github.com/{OWNER}/{app.repo}/actions/runs/{number}",
                        "LeadTimeSec": rng.randint(200, 3000),
                    }
                )
        return DeployLog(rows, truncated=False)

    def revisions(self, app: App) -> list[Revision]:
        return [
            Revision(
                f"{app.service}-{n:05}-demo",
                f"v0.{n}.0",
                self._now() - timedelta(days=(8 - n) * 3, hours=6),
            )
            for n in range(8, 3, -1)
        ]

    def runs(self, app: App) -> list[Run]:
        rng, now = random.Random(2), self._now()  # noqa: S311
        return [
            Run(
                job,
                f"{job}-demo{day}",
                "failed" if (job, day) == ("health-garmin", 0) else "succeeded",
                now - timedelta(days=day, hours=index + 1),
                float(rng.randint(15, 90)),
            )
            for day in range(7)
            for index, job in enumerate(_JOBS.get(app.repo, ()))
        ]

    def _costs(self) -> list[dict[str, Any]]:
        rng, today = random.Random(3), self._now().date()  # noqa: S311
        projects = [*(app.project for app in apps()), "jaywithers-platform"]
        return [
            {
                "Day": (today - timedelta(days=ago)).isoformat(),
                "Project": project,
                "Service": service,
                "Sku": sku,
                "Currency": "GBP",
                "Cost": (net := round(rng.random() / 40, 4)),
                "Gross": net + 0.01,
            }
            for ago in range(1, 62)
            for project in projects
            for service, sku in _SERVICES
        ]

    def _findings(self) -> list[dict[str, Any]]:
        created = times.stamp(self._now() - timedelta(days=12))
        base = {"State": "open", "Package": "", "Fixable": True, "CreatedAt": created}
        url = f"https://github.com/{OWNER}/health/security"

        def row(repo: str, tool: str, severity: str, **more: Any) -> dict[str, Any]:
            return {**base, "Repo": repo, "Tool": tool, "Severity": severity, **more}

        return [
            row("health", "trivy", "high", CveId="CVE-0000-0001", Package="demo-lib",
                Location="Dockerfile:1", Summary="Demo overflow", AlertUrl=url),
            row("health", "trivy", "critical", CveId="CVE-0000-0002", Package="demo-os",
                Fixable=False, Summary="Demo, no fix yet"),
            row("health", "checkov", "waived", State="accepted", RuleId="CKV_DEMO_1",
                Location="terraform/main.tf:1", Summary="demo reason"),
            row("gcp-observability", "none", ""),
            row("gcp-landingzone", "dependabot", "medium", CveId="CVE-0000-0003",
                Summary="Demo advisory", Location="uv.lock"),
        ]  # fmt: skip

    def _delivery(self) -> list[dict[str, Any]]:
        def stamp(days: int) -> str:
            return times.stamp(self._now() - timedelta(days=days))

        repos = ("health", "gcp-observability", "gcp-landingzone")
        rows: list[dict[str, Any]] = [
            {
                "Repo": repo,
                "Kind": kind,
                "Summary": f"{kind}: demo change {number} in {repo}",
                "Version": f"v0.{number}.0",
                "HappenedAt": stamp((8 - number) * 3 + 1),
                "ReleasedAt": stamp((8 - number) * 3 + 1),
                "Url": f"https://github.com/{OWNER}/{repo}/pull/{number}",
            }
            for repo in repos
            for number, kind in enumerate(("feat", "fix", "renovate", "feat", "fix"), 3)
        ]
        rows += [
            {
                "Repo": "health",
                "Kind": "vuln-fixed",
                "Summary": f"CVE-0000-00{days}",
                "Severity": "high",
                "StartedAt": stamp(days + 10),
                "HappenedAt": stamp(10),
                "Url": f"https://github.com/{OWNER}/health/security",
            }
            for days in (2, 9, 20)
        ]
        return rows

    def feed(self, name: str, since: datetime) -> FeedRun:
        rows = {
            feed.COSTS: self._costs,
            feed.VULNERABILITIES: self._findings,
            feed.DELIVERY: self._delivery,
        }[name]()
        return FeedRun(rows, self._now() - timedelta(hours=3), _RUN)

    def ops(self, since: datetime) -> OpsLog:
        when = times.stamp(self._now() - timedelta(hours=3))
        rows = [
            {
                "TimeGenerated": when,
                "Kind": kind,
                "Status": "ok",
                "Detail": "Demo run.",
                "RunUrl": _RUN,
            }
            for kind in ("cost-feed", "vuln-feed", "delivery-feed")
        ]
        return OpsLog(rows, truncated=False)

    def errors_outside(self, since: datetime, projects: tuple[str, ...]) -> ErrorLog:
        lines = [x for x in self.errors(since, None).lines if x.project not in projects]
        return ErrorLog(lines, truncated=False)

    def errors(self, since: datetime, project: str | None) -> ErrorLog:
        now = self._now()
        lines = [
            ErrorLine(now - timedelta(hours=hours), app.project, app.service, message)
            for app in apps()
            for hours, message in (
                (2, "ERROR demo: request 4821 timed out"),
                (30, "ERROR demo: request 977 timed out"),
                (50, "CRITICAL demo: could not read the object"),
            )
        ]
        lines += [ErrorLine(now - timedelta(hours=5), "jaywithers-platform", "ghcr", "ERROR demo")]
        return ErrorLog([x for x in lines if project in (None, x.project)], truncated=False)

    def requests(self, app: App, since: datetime) -> Traffic:
        rng, today = random.Random(app.repo), self._now().date()  # noqa: S311
        days = {
            today - timedelta(days=ago): {
                "2xx": rng.randint(40, 200),
                "4xx": rng.randint(0, 5),
                "5xx": 1 if ago % 11 == 3 else 0,
            }
            for ago in range(28)
        }
        return Traffic(days, [(50.0, 100.0, 900), (400.0, 800.0, 80), (1200.0, 2000.0, 20)])

    def ping(self) -> None:
        return None
