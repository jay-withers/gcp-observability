"""The pages. Every read is allowed to fail: its section then says it couldn't."""

from __future__ import annotations

import logging
import os
from collections.abc import Callable
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

from appkit import csrf
from fastapi import APIRouter, Form, HTTPException, Request, status
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.templating import Jinja2Templates

from .. import deploys, errors, slo, times
from ..model import Deploy, Run
from ..settings import App, apps, settings
from ..sources import Refused, Source
from . import deps

logger = logging.getLogger(__name__)

PACKAGE_DIR = Path(__file__).resolve().parent.parent
STATIC_DIR = PACKAGE_DIR / "static"

# Logs are kept 30 days.
HISTORY_DAYS = 30
ERROR_DAYS = 7

templates = Jinja2Templates(directory=str(PACKAGE_DIR / "templates"))
templates.env.globals.update(
    csrf_token=csrf.token,
    app_version=lambda: os.environ.get("IMAGE_TAG", "").strip(),
    ago=times.ago,
    duration=times.duration,
    HISTORY_DAYS=HISTORY_DAYS,
    ERROR_DAYS=ERROR_DAYS,
    WINDOW_DAYS=slo.WINDOW_DAYS,
    LATENCY_MS=slo.LATENCY_MS,
)

public = APIRouter()
router = APIRouter()


def _read[T](read: Callable[..., T], *args: Any) -> T | None:
    """None when the read failed, whatever the reason: one section, never a 500."""
    try:
        return read(*args)
    except Refused as exc:
        logger.warning("read refused: %s", exc)
    except Exception:
        logger.exception("read failed")
    return None


class Page:
    """One request's reads, all as of the same moment."""

    def __init__(self, request: Request) -> None:
        self.request = request
        self.source: Source = request.app.state.source
        # Whole five minutes, so a read's arguments hold still long enough to be reused.
        now = datetime.now(UTC)
        self.now = now
        self._floor = now.replace(minute=now.minute - now.minute % 5, second=0, microsecond=0)
        self.days = [now.date() - timedelta(days=n) for n in range(slo.WINDOW_DAYS - 1, -1, -1)]

    def deploys(self) -> list[Deploy] | None:
        rows = _read(self.source.deploys, self._floor - timedelta(days=HISTORY_DAYS))
        return None if rows is None else deploys.trusted(rows)

    def revisions(self, app: App) -> Any:
        return _read(self.source.revisions, app)

    def runs(self, app: App) -> list[Run] | None:
        runs = _read(self.source.runs, app)
        since = self._floor - timedelta(days=HISTORY_DAYS)
        return None if runs is None else [r for r in runs if r.created >= since]

    def errors(self, app: App | None = None) -> dict[str, Any] | None:
        since = self._floor - timedelta(days=ERROR_DAYS)
        log = _read(self.source.errors, since, app.project if app else None)
        if log is None:
            return None
        return {"lines": log.lines, "groups": errors.group(log.lines), "truncated": log.truncated}

    def figures(self, app: App) -> slo.Figures | None:
        start = datetime.combine(self.days[0], datetime.min.time(), UTC)
        traffic = _read(self.source.requests, app, start)
        return None if traffic is None else slo.measure(traffic, self.days)

    def render(self, template: str, **context: Any) -> HTMLResponse:
        return templates.TemplateResponse(
            self.request,
            template,
            {
                "now": self.now,
                "demo": settings().use_demo,
                "chart_library": Path(settings().vendor_dir, "echarts.min.js").is_file(),
                **context,
            },
        )


def _failing(runs: list[Run]) -> list[Run]:
    """The jobs whose latest finished run failed."""
    latest: dict[str, Run] = {}
    for run in runs:
        if run.status != "running":
            latest.setdefault(run.job, run)
    return [r for r in latest.values() if r.status == "failed"]


def _stacked(days: list[date], series: list[tuple[str, str, list[int]]]) -> dict[str, Any]:
    return {
        "dates": [d.isoformat() for d in days],
        "series": [{"name": name, "token": token, "data": data} for name, token, data in series],
    }


def _requests_chart(days: list[date], figures: slo.Figures) -> dict[str, Any]:
    tokens = {"2xx": "good", "3xx": "neutral", "4xx": "warning", "5xx": "critical"}
    return _stacked(days, [(c, f"--status-{tokens[c]}", figures.daily[c]) for c in slo.CLASSES])


def _deploys_chart(page: Page, rows: list[Deploy]) -> dict[str, Any]:
    days = [page.now.date() - timedelta(days=n) for n in range(HISTORY_DAYS - 1, -1, -1)]
    tokens = ("good", "neutral", "warning", "critical")
    return _stacked(
        days,
        [
            (
                outcome.replace("_", " "),
                f"--status-{token}",
                [sum(d.when.date() == day and d.outcome == outcome for d in rows) for day in days],
            )
            for outcome, token in zip(deploys.OUTCOMES, tokens, strict=True)
        ],
    )


# --- login -------------------------------------------------------------------


def _login_page(request: Request, error: str = "", code: int = 200) -> HTMLResponse:
    return templates.TemplateResponse(
        request, "login.html", {"error": error, "demo": False}, status_code=code
    )


@public.get("/login", response_class=HTMLResponse, include_in_schema=False)
def login_form(request: Request) -> Any:
    return _login_page(request)


@public.post("/login", include_in_schema=False)
def login(
    request: Request, passcode: str = Form(default=""), csrf_token: str = Form(default="")
) -> Any:
    # Before the passcode, so a forged post can't even try one.
    if not csrf.valid(request, csrf_token):
        error = (
            "That form expired. Try again."
            if request.cookies.get(csrf.COOKIE_NAME)
            else "Signing in needs cookies."
        )
        return _login_page(request, error, status.HTTP_403_FORBIDDEN)
    if not deps.gate.check_passcode(passcode):
        # Wrong and unconfigured passcodes get the same message.
        return _login_page(request, "That is not it.", status.HTTP_401_UNAUTHORIZED)
    response = RedirectResponse("/", status_code=status.HTTP_303_SEE_OTHER)
    response.set_cookie(
        deps.COOKIE_NAME,
        deps.gate.issue(),
        max_age=settings().cookie_max_age_seconds,
        httponly=True,
        secure=True,
        samesite="lax",
    )
    return response


# --- pages -------------------------------------------------------------------


@router.get("/", response_class=HTMLResponse)
def overview(request: Request) -> Any:
    page = Page(request)
    rows = page.deploys()
    log = page.errors()
    tiles: list[dict[str, Any]] = []
    for app in apps():
        runs = page.runs(app)
        # Per project: the estate-wide read is capped, and another's flood would fill it.
        own = page.errors(app)
        tiles.append(
            {
                "app": app,
                "latest": next((d for d in rows or [] if d.repo == app.repo), None),
                "failing": None if runs is None else _failing(runs),
                "errors": own,
                "figures": page.figures(app),
            }
        )
    failing = [t["failing"] for t in tiles]
    figures = [t["figures"] for t in tiles]
    return page.render(
        "home.html",
        tiles=tiles,
        deploys=rows,
        log=log,
        # A total over only the apps that could be read would pass for the whole.
        failing=None if None in failing else sum(map(len, failing)),
        requests=None if None in figures else sum(f.total for f in figures),
    )


@router.get("/apps/{repo}", response_class=HTMLResponse)
def app_page(request: Request, repo: str) -> Any:
    app = next((a for a in apps() if a.repo == repo), None)
    if app is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND)
    page = Page(request)
    rows = page.deploys()
    figures = page.figures(app)
    return page.render(
        "app.html",
        app=app,
        deploys=None if rows is None else [d for d in rows if d.repo == app.repo][:10],
        revisions=page.revisions(app),
        runs=page.runs(app),
        figures=figures,
        log=page.errors(app),
        charts={"requests": _requests_chart(page.days, figures)} if figures else {},
    )


@router.get("/deploys", response_class=HTMLResponse)
def deploys_page(request: Request) -> Any:
    page = Page(request)
    rows = page.deploys()
    return page.render(
        "deploys.html",
        deploys=rows,
        revisions=[(app, page.revisions(app)) for app in apps()],
        charts={"deploys": _deploys_chart(page, rows)} if rows else {},
    )


@router.get("/jobs", response_class=HTMLResponse)
def jobs_page(request: Request) -> Any:
    page = Page(request)
    return page.render("jobs.html", jobs=[(app, page.runs(app)) for app in apps()])


@router.get("/errors", response_class=HTMLResponse)
def errors_page(request: Request) -> Any:
    page = Page(request)
    return page.render("errors.html", log=page.errors())


@router.get("/requests", response_class=HTMLResponse)
def requests_page(request: Request) -> Any:
    page = Page(request)
    measured = [(app, page.figures(app)) for app in apps()]
    return page.render(
        "requests.html",
        measured=measured,
        charts={app.repo: _requests_chart(page.days, f) for app, f in measured if f},
    )
