"""The pages. Every read is allowed to fail: its section then says it couldn't."""

from __future__ import annotations

import os
from collections.abc import Callable
from datetime import date, timedelta
from functools import partial
from typing import Any

from appkit import csrf
from appkit.googlesignin import CALLBACK_PATH, Refusal
from fastapi import APIRouter, Form, Request, status
from fastapi.responses import HTMLResponse, RedirectResponse

from .. import costs, deploys, feed, slo, times
from ..model import Deploy, Run
from ..settings import App, apps, settings
from . import deps, feed_pages
from .page import ERROR_DAYS, HISTORY_DAYS, Page, Reads, stacked, templates


def _title(deploy: Deploy) -> str:
    return next((a.title for a in apps() if a.repo == deploy.repo), deploy.app)


def failing_jobs(runs: list[Run]) -> list[Run]:
    """The jobs whose latest finished run failed."""
    latest: dict[str, Run] = {}
    for run in runs:
        if run.status != "running":
            latest.setdefault(run.job, run)
    return [r for r in latest.values() if r.status == "failed"]


def _job_runs(runs: list[Run], history: int = 20) -> dict[str, Any]:
    """Each job's latest run, failing jobs first, then the rest so none is crowded out."""
    latest: dict[str, Run] = {}
    for run in runs:
        latest.setdefault(run.job, run)
    failed = {r.job: r for r in failing_jobs(runs)}
    first = []
    for job, run in sorted(latest.items(), key=lambda item: item[0] not in failed):
        first.append(run)
        # A retry still going doesn't hide the failure before it.
        if job in failed and failed[job] != run:
            first.append(failed[job])
    older = [r for r in runs if r not in first]
    return {"latest": first, "history": older[:history], "hidden": len(older[history:])}


templates.env.globals.update(
    csrf_token=csrf.token,
    app_version=lambda: os.environ.get("IMAGE_TAG", "").strip(),
    ago=times.ago,
    duration=times.duration,
    title_of=_title,
    job_runs=_job_runs,
    HISTORY_DAYS=HISTORY_DAYS,
    ERROR_DAYS=ERROR_DAYS,
    stamp=times.stamp,
    COST_DAYS=costs.DAYS,
    WINDOW_DAYS=slo.WINDOW_DAYS,
    LATENCY_MS=slo.LATENCY_MS,
)

public = APIRouter()
router = APIRouter()


def _plural(count: int, noun: str, more: bool = False) -> str:
    return f"{count}{'+' if more else ''} {noun}{'s' if count != 1 or more else ''}"


def _badges(
    failing: list[Run] | None, log: dict[str, Any] | None, figures: slo.Figures | None
) -> list[tuple[str, str]]:
    """(status, label) for everything wrong with an app; "ok" only if all of it was read."""
    badges = []
    if failing:
        badges.append(("failed", f"{_plural(len(failing), 'job')} failing"))
    if figures:
        statuses = {figures.availability.status, figures.latency.status}
        if "budget spent" in statuses:
            badges.append(("budget spent", "budget spent"))
        elif "at risk" in statuses:
            badges.append(("at risk", "SLO at risk"))
    if log and log["lines"]:
        badges.append(("at risk", _plural(len(log["lines"]), "error", log["truncated"])))
    elif log and log["truncated"]:
        badges.append(("unknown", "errors incomplete"))
    if not badges and failing is not None and log is not None and figures is not None:
        badges.append(("ok", "ok"))
    return badges


def summary(page: Reads, app: App, rows: list[Deploy] | None) -> dict[str, Any]:
    """One app's headline figures, for its tile and its page."""
    mine = None if rows is None else [d for d in rows if d.repo == app.repo]
    # What's running is the newest deploy that stayed; a later one that didn't is news.
    live = next((d for d in mine or [] if d.outcome in ("success", "untested")), None)
    since = mine or []
    if live:
        since = since[: since.index(live)]
    failure = next((d for d in since if d.outcome in ("failed", "rolled_back")), None)
    runs = page.runs(app)
    failing = None if runs is None else failing_jobs(runs)
    # Per project: the estate-wide read is capped, and another's flood would fill it.
    log = page.errors(app)
    figures = page.figures(app)
    return {
        "app": app,
        "deploys": mine,
        "live": live,
        "failure": failure,
        "runs": runs,
        "failing": failing,
        "errors": log,
        "figures": figures,
        "badges": _badges(failing, log, figures),
    }


def _requests_chart(days: list[date], figures: slo.Figures) -> dict[str, Any]:
    tokens = {"2xx": "good", "3xx": "neutral", "4xx": "warning", "5xx": "critical"}
    return stacked(days, [(c, f"--status-{tokens[c]}", figures.daily[c]) for c in slo.CLASSES])


def _deploys_chart(page: Page, rows: list[Deploy]) -> dict[str, Any]:
    days = [page.now.date() - timedelta(days=n) for n in range(HISTORY_DAYS - 1, -1, -1)]
    tokens = ("good", "neutral", "warning", "critical")
    return stacked(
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


REFUSALS = {
    Refusal.CANCELLED: "Signing in with Google was cancelled.",
    Refusal.EXPIRED: "That sign-in expired. Try again.",
    Refusal.NOT_ALLOWED: "That Google account isn't allowed here.",
    Refusal.FAILED: "Signing in with Google didn't work. Try again, or use the passcode.",
}


def _login_page(request: Request, error: str = "", code: int = 200) -> HTMLResponse:
    # Absolute: the run.app address answers too, but the callback comes back to this one
    # and needs the cookie the start sets.
    google_url = f"{settings().base_url}/login/google" if deps.google.available() else ""
    return templates.TemplateResponse(
        request,
        "login.html",
        {"error": error, "demo": False, "google_url": google_url},
        status_code=code,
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
        return _login_page(request, "That passcode isn't right.", status.HTTP_401_UNAUTHORIZED)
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


@public.get("/login/google", include_in_schema=False)
def google_start() -> Any:
    return deps.google.start()


@public.get(CALLBACK_PATH, include_in_schema=False)
def google_callback(request: Request) -> Any:
    return deps.google.finish(
        request,
        to="/",
        refused=lambda why: _login_page(request, REFUSALS[why], status.HTTP_403_FORBIDDEN),
    )


# --- pages -------------------------------------------------------------------


@router.get("/", response_class=HTMLResponse)
def overview(request: Request) -> Any:
    page = Page(request)
    feeds = (feed.COSTS, feed.VULNERABILITIES, feed.DELIVERY)
    page.summaries_ahead(
        apps(), page.errors, page.feed_checks, *(partial(page.feed, name) for name in feeds)
    )
    rows, cut = page.deploys()
    log = page.errors()
    tiles = [summary(page, app, rows) for app in apps()]
    failing = [t["failing"] for t in tiles]
    figures = [t["figures"] for t in tiles]
    security = page.findings()
    found = feed_pages.open_findings(security, page)
    return page.render(
        "home.html",
        spend=page.spend(page.feed(feed.COSTS)),
        checks=page.feed_checks(),
        security=security,
        to_act_on=len(found["still_open"][0]) if found["still_open"] else 0,
        unscanned=found["unscanned"],
        shipped=feed_pages.shipped(page, rows),
        tiles=tiles,
        deploys=rows,
        cut=cut,
        log=log,
        # A total over only the apps that could be read would pass for the whole.
        failing=None if None in failing else sum(map(len, failing)),
        requests=None if None in figures else sum(f.total for f in figures),
    )


def _find(repo: str) -> App | None:
    return next((a for a in apps() if a.repo == repo), None)


def _not_found(request: Request) -> HTMLResponse:
    return Page(request).render("notfound.html", code=status.HTTP_404_NOT_FOUND)


@router.get("/apps/{repo}", response_class=HTMLResponse)
def app_page(request: Request, repo: str) -> Any:
    if (app := _find(repo)) is None:
        return _not_found(request)
    page = Page(request)
    page.summaries_ahead((app,), partial(page.feed, feed.COSTS))
    rows, cut = page.deploys()
    t = summary(page, app, rows)
    return page.render("app.html", app=app, t=t, cut=cut, spend=app_spend(page, app))


def _app_deploys(page: Page, app: App) -> dict[str, Any]:
    rows, cut = page.deploys()
    return {
        "deploys": None if rows is None else [d for d in rows if d.repo == app.repo],
        "cut": cut,
        "revisions": page.revisions(app),
    }


def app_spend(page: Reads, app: App) -> dict[str, Any]:
    return page.spend(page.feed(feed.COSTS), lambda p: p == app.project, "Service")


def _app_costs(page: Page, app: App) -> dict[str, Any]:
    spend = app_spend(page, app)
    return {"spend": spend, "charts": feed_pages.spend_chart(spend)}


def _app_requests(page: Page, app: App) -> dict[str, Any]:
    figures = page.figures(app)
    charts = {"requests": _requests_chart(page.days, figures)} if figures else {}
    return {"figures": figures, "charts": charts}


# Each app's own pages: the title, and the reads it makes.
VIEWS: dict[str, tuple[str, Callable[[Page, App], dict[str, Any]]]] = {
    "deploys": ("Deploys", _app_deploys),
    "jobs": ("Jobs", lambda page, app: {"runs": page.runs(app)}),
    "errors": ("Errors", lambda page, app: {"log": page.errors(app)}),
    "requests": ("Requests and SLOs", _app_requests),
    "costs": ("Costs", _app_costs),
}


@router.get("/apps/{repo}/{view}", response_class=HTMLResponse)
def app_view(request: Request, repo: str, view: str) -> Any:
    if (app := _find(repo)) is None or view not in VIEWS:
        return _not_found(request)
    title, read = VIEWS[view]
    page = Page(request)
    return page.render("app_view.html", app=app, view=view, title=title, **read(page, app))


@router.get("/deploys", response_class=HTMLResponse)
def deploys_page(request: Request) -> Any:
    page = Page(request)
    rows, cut = page.deploys()
    return page.render(
        "deploys.html",
        deploys=rows,
        cut=cut,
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
