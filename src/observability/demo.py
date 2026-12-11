"""Made-up data, for local work with no Google Cloud."""

from __future__ import annotations

import random
from datetime import datetime, timedelta
from typing import Any

from . import times
from .deploys import OWNER
from .model import DeployLog, ErrorLine, ErrorLog, Revision, Run, Traffic
from .settings import App, apps

_JOBS = {"health": ("health-insight", "health-garmin", "health-backup")}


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
