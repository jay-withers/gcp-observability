"""One moment's reads, and how a page renders them. A read may fail: it then gives None."""

from __future__ import annotations

import logging
from collections.abc import Callable
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

from fastapi import Request
from fastapi.responses import HTMLResponse
from fastapi.templating import Jinja2Templates

from .. import checks, costs, deploys, errors, feed, security, slo
from ..model import Deploy, ErrorLog, FeedRun, Run
from ..settings import App, apps, settings
from ..sources import Refused, Source

logger = logging.getLogger(__name__)

PACKAGE_DIR = Path(__file__).resolve().parent.parent
STATIC_DIR = PACKAGE_DIR / "static"

# Logs are kept 30 days.
HISTORY_DAYS = 30
ERROR_DAYS = 7
# How long a feed's run is still shown, and when it is called stale.
FEED_DAYS = 7
FEED_STALE = timedelta(hours=36)

templates = Jinja2Templates(directory=str(PACKAGE_DIR / "templates"))


def stacked(days: list[date], series: list[tuple[str, str, list[int]]]) -> dict[str, Any]:
    """A chart of stacked daily bars, as app.js draws it."""
    return {
        "dates": [d.isoformat() for d in days],
        "series": [{"name": name, "token": token, "data": data} for name, token, data in series],
    }


def _read[T](read: Callable[..., T], *args: Any) -> T | None:
    """None when the read failed, whatever the reason: one section, never a 500."""
    try:
        return read(*args)
    except Refused as exc:
        logger.warning("read refused: %s", exc)
    except Exception:
        logger.exception("read failed")
    return None


class Reads:
    """A page's or a tool's reads, all as of the same moment."""

    def __init__(self, source: Source) -> None:
        self.source = source
        # Whole five minutes, so a read's arguments hold still long enough to be reused.
        now = datetime.now(UTC)
        self.now = now
        self._floor = now.replace(minute=now.minute - now.minute % 5, second=0, microsecond=0)
        self.days = [now.date() - timedelta(days=n) for n in range(slo.WINDOW_DAYS - 1, -1, -1)]

    def deploys(self) -> tuple[list[Deploy] | None, bool]:
        """The believable rows, and whether older ones went unread."""
        log = _read(self.source.deploys, self._floor - timedelta(days=HISTORY_DAYS))
        return (None, False) if log is None else (deploys.trusted(log.rows), log.truncated)

    def revisions(self, app: App) -> Any:
        return _read(self.source.revisions, app)

    def runs(self, app: App) -> list[Run] | None:
        runs = _read(self.source.runs, app)
        since = self._floor - timedelta(days=HISTORY_DAYS)
        return None if runs is None else [r for r in runs if r.created >= since]

    def errors(self, app: App | None = None) -> dict[str, Any] | None:
        since = self._floor - timedelta(days=ERROR_DAYS)
        return self._grouped(_read(self.source.errors, since, app.project if app else None))

    def platform_errors(self) -> dict[str, Any] | None:
        """The lines of every project that is no app's."""
        since = self._floor - timedelta(days=ERROR_DAYS)
        projects = tuple(a.project for a in apps())
        return self._grouped(_read(self.source.errors_outside, since, projects))

    def _grouped(self, log: ErrorLog | None) -> dict[str, Any] | None:
        if log is None:
            return None
        return {"lines": log.lines, "groups": errors.group(log.lines), "truncated": log.truncated}

    def feed(self, name: str) -> FeedRun | None:
        return _read(self.source.feed, name, self._floor - timedelta(days=FEED_DAYS))

    def stale(self, run: FeedRun | None) -> bool:
        return run is not None and run.when is not None and self.now - run.when > FEED_STALE

    def spend(
        self,
        run: FeedRun | None,
        keep: Callable[[str], bool] = lambda project: True,
        series_by: str = "Project",
    ) -> dict[str, Any]:
        """A costs run, summed over the projects `keep` picks."""
        view = None
        if run is not None:
            view = costs.summarise(
                run.rows,
                self.now.date(),
                keep=keep,
                series_by=series_by,
                titles={a.project: a.title for a in apps()},
            )
        return {
            "run": run,
            "view": view,
            # The run has rows, so a missing view is only about what `keep` picked.
            "recorded": run is not None and bool(costs.parse(run.rows)),
            "stale": self.stale(run),
            "budget": settings().monthly_budget,
        }

    def findings(self) -> dict[str, Any]:
        """The security feed's repositories; None when there is no run to judge by."""
        run = self.feed(feed.VULNERABILITIES)
        repos = None if run is None or run.when is None else security.build(run.rows)
        return {"run": run, "repos": repos, "stale": self.stale(run)}

    def feed_checks(self) -> list[checks.Check] | None:
        log = _read(self.source.ops, self._floor - timedelta(days=FEED_DAYS))
        return None if log is None else checks.current(log.rows, self.now, log.truncated)

    def figures(self, app: App) -> slo.Figures | None:
        start = datetime.combine(self.days[0], datetime.min.time(), UTC)
        traffic = _read(self.source.requests, app, start)
        return None if traffic is None else slo.measure(traffic, self.days)


class Page(Reads):
    """One request's reads, and its template rendered."""

    def __init__(self, request: Request) -> None:
        super().__init__(request.app.state.source)
        self.request = request

    def render(self, template: str, *, code: int = 200, **context: Any) -> HTMLResponse:
        return templates.TemplateResponse(
            self.request,
            template,
            {
                "now": self.now,
                "demo": settings().use_demo,
                "chart_library": Path(settings().vendor_dir, "echarts.min.js").is_file(),
                **context,
            },
            status_code=code,
        )
