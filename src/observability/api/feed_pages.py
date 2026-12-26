"""The costs, platform, security and delivery pages, all read from the scheduled feeds."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Request, status
from fastapi.responses import HTMLResponse

from .. import delivery, feed
from ..model import Deploy
from ..settings import apps
from .page import Page, Reads, stacked, templates

router = APIRouter()
templates.env.globals.update(
    FIX_DAYS=delivery.FIX_DAYS, WEEKS=delivery.WEEKS, length=delivery.format_length
)

PLATFORM_VIEWS = {"checks": "Checks", "costs": "Costs", "errors": "Errors"}


def _app_projects() -> tuple[str, ...]:
    return tuple(a.project for a in apps())


def spend_chart(spend: dict[str, Any]) -> dict[str, Any]:
    if (view := spend["view"]) is None:
        return {}
    series = [(name, f"--series-{i}", values) for i, (name, values) in enumerate(view.series, 1)]
    return {"spend": {**stacked(view.dates, series), "money": view.symbol}}


def platform_spend(page: Reads) -> dict[str, Any]:
    projects = _app_projects()
    return page.spend(page.feed(feed.COSTS), lambda p: p not in projects, "Service")


def shipped(page: Reads, deploys: list[Deploy] | None) -> dict[str, Any]:
    """The delivery run and what it says shipped."""
    run = page.feed(feed.DELIVERY)
    view = None
    if run is not None and run.when is not None:
        view = delivery.shipped(run.rows, deploys or None, page.now)
    return {"run": run, "view": view, "stale": page.stale(run)}


def open_findings(found: dict[str, Any], page: Reads) -> dict[str, Any]:
    """What is still open, and whether any repo's sources were off."""
    repos = found["repos"]
    return {
        "still_open": None if repos is None else delivery.still_open(repos, page.now),
        "unscanned": any(r.off for r in repos or []),
    }


def _not_found(page: Page) -> HTMLResponse:
    return page.render("notfound.html", code=status.HTTP_404_NOT_FOUND)


@router.get("/costs", response_class=HTMLResponse)
def costs_page(request: Request) -> Any:
    page = Page(request)
    spend = page.spend(page.feed(feed.COSTS))
    return page.render("costs.html", spend=spend, charts=spend_chart(spend))


@router.get("/platform", response_class=HTMLResponse)
def platform_page(request: Request) -> Any:
    page = Page(request)
    return page.render(
        "platform.html",
        checks=page.feed_checks(),
        spend=platform_spend(page),
        log=page.platform_errors(),
    )


@router.get("/platform/{view}", response_class=HTMLResponse)
def platform_view(request: Request, view: str) -> Any:
    page = Page(request)
    if view not in PLATFORM_VIEWS:
        return _not_found(page)
    context: dict[str, Any] = {}
    if view == "checks":
        context["checks"] = page.feed_checks()
    elif view == "costs":
        context["spend"] = spend = platform_spend(page)
        context["charts"] = spend_chart(spend)
    else:
        context["log"] = page.platform_errors()
    return page.render("platform_view.html", view=view, title=PLATFORM_VIEWS[view], **context)


@router.get("/security", response_class=HTMLResponse)
def security_page(request: Request) -> Any:
    page = Page(request)
    return page.render("security.html", found=page.findings())


@router.get("/security/{repo}", response_class=HTMLResponse)
def security_repo(request: Request, repo: str) -> Any:
    page = Page(request)
    found = page.findings()
    match = next((r for r in found["repos"] or [] if r.repo == repo), None)
    # With nothing read there is no telling, so a covered repo's page says that.
    if match is None and (found["repos"] or repo not in feed.covered_repos()):
        return _not_found(page)
    return page.render("security_repo.html", name=repo, repo=match, found=found)


def delivery_context(page: Reads) -> dict[str, Any]:
    deploys, cut = page.deploys()
    ship = shipped(page, deploys)
    security = page.findings()
    fixed = None
    if ship["view"] is not None:
        fixed = delivery.vulnerability_repairs(ship["run"].rows)
    return {
        "shipped": ship,
        "security": security,
        "deploys_read": deploys is not None,
        "cut": cut,
        "broken": delivery.deploy_repairs(deploys) if deploys else None,
        "fixed": fixed,
        **open_findings(security, page),
    }


@router.get("/delivery", response_class=HTMLResponse)
def delivery_page(request: Request) -> Any:
    page = Page(request)
    return page.render("delivery.html", **delivery_context(page))


@router.get("/delivery/shipped", response_class=HTMLResponse)
def delivery_shipped(request: Request) -> Any:
    page = Page(request)
    context = delivery_context(page)
    charts = {}
    if view := context["shipped"]["view"]:
        charts["shipped"] = stacked(
            [w.date() for w in view.weeks],
            [
                ("Features", "--series-1", view.weekly_features),
                ("Fixes", "--series-2", view.weekly_fixes),
            ],
        )
    return page.render("delivery_shipped.html", charts=charts, **context)


@router.get("/delivery/fixes", response_class=HTMLResponse)
def delivery_fixes(request: Request) -> Any:
    page = Page(request)
    context = delivery_context(page)
    charts = {}
    for name, repairs in (("deploy_fixes", context["broken"]), ("vuln_fixes", context["fixed"])):
        if repairs and repairs.fixed:
            charts[name] = {
                "labels": [label for label, _ in repairs.buckets],
                "series": [
                    {
                        "name": "Fixed",
                        "token": "--series-1",
                        "data": [count for _, count in repairs.buckets],
                    }
                ],
            }
    return page.render("delivery_fixes.html", charts=charts, **context)
