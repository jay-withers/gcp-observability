"""One moment's reads, and how a page renders them. A read may fail: it then gives None."""

from __future__ import annotations

import logging
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from contextvars import copy_context
from datetime import UTC, date, datetime, timedelta
from functools import partial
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

# Under the 10 connections a session keeps to each host.
AT_ONCE = 8

templates = Jinja2Templates(directory=str(PACKAGE_DIR / "templates"))


def stacked(days: list[date], series: list[tuple[str, str, list[int]]]) -> dict[str, Any]:
    """A chart of stacked daily bars, as app.js draws it."""
    return {
        "dates": [d.isoformat() for d in days],
        "series": [{"name": name, "token": token, "data": data} for name, token, data in series],
    }


class Reads:
    """A page's or a tool's reads, all as of the same moment."""

    def __init__(self, source: Source) -> None:
        self.source = source
        self._done: dict[tuple[Any, ...], Any] = {}
        # Whole five minutes, so a read's arguments hold still long enough to be reused.
        now = datetime.now(UTC)
        self.now = now
        self._floor = now.replace(minute=now.minute - now.minute % 5, second=0, microsecond=0)
        self.days = [now.date() - timedelta(days=n) for n in range(slo.WINDOW_DAYS - 1, -1, -1)]

    def ahead(self, *calls: Callable[[], object]) -> None:
        """Make these reads at once. The same ones made later then take no time."""
        with ThreadPoolExecutor(AT_ONCE, "ahead") as pool:
            for call in calls:
                # Its own copy of the context, which ties each read to the page being timed.
                pool.submit(copy_context().run, call)

    def summaries_ahead(self, of: tuple[App, ...], *calls: Callable[[], object]) -> None:
        """What `routes.summary` reads for each app, and `calls`, at once."""
        reads = (self.runs, self.errors, self.figures)
        self.ahead(self.deploys, *calls, *(partial(read, app) for read in reads for app in of))

    def _read[T](self, read: Callable[..., T], *args: Any) -> T | None:
        """None when the read failed, whatever the reason: one section, never a 500."""
        key = (read.__name__, *args)
        if key not in self._done:
            self._done[key] = self._attempt(read, *args)
        done: T | None = self._done[key]
        return done

    def _attempt[T](self, read: Callable[..., T], *args: Any) -> T | None:
        try:
            return read(*args)
        except Refused as exc:
            logger.warning("read refused: %s", exc)
        except Exception:
            logger.exception("read failed")
        return None

    def deploys(self) -> tuple[list[Deploy] | None, bool]:
        """The believable rows, and whether older ones went unread."""
        log = self._read(self.source.deploys, self._floor - timedelta(days=HISTORY_DAYS))
        return (None, False) if log is None else (deploys.trusted(log.rows), log.truncated)

    def revisions(self, app: App) -> Any:
        return self._read(self.source.revisions, app)

    def runs(self, app: App) -> list[Run] | None:
        runs = self._read(self.source.runs, app)
        since = self._floor - timedelta(days=HISTORY_DAYS)
        return None if runs is None else [r for r in runs if r.created >= since]

    def errors(self, app: App | None = None) -> dict[str, Any] | None:
        since = self._floor - timedelta(days=ERROR_DAYS)
        return self._grouped(self._read(self.source.errors, since, app.project if app else None))

    def platform_errors(self) -> dict[str, Any] | None:
        """The lines of every project that is no app's."""
        since = self._floor - timedelta(days=ERROR_DAYS)
        projects = tuple(a.project for a in apps())
        return self._grouped(self._read(self.source.errors_outside, since, projects))

    def _grouped(self, log: ErrorLog | None) -> dict[str, Any] | None:
        if log is None:
            return None
        return {"lines": log.lines, "groups": errors.group(log.lines), "truncated": log.truncated}

    def feed(self, name: str) -> FeedRun | None:
        return self._read(self.source.feed, name, self._floor - timedelta(days=FEED_DAYS))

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
        log = self._read(self.source.ops, self._floor - timedelta(days=FEED_DAYS))
        return None if log is None else checks.current(log.rows, self.now, log.truncated)

    def figures(self, app: App) -> slo.Figures | None:
        start = datetime.combine(self.days[0], datetime.min.time(), UTC)
        traffic = self._read(self.source.requests, app, start)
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
