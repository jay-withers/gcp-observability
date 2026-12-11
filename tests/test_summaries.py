"""What the tiles and short lists say, and don't leave out."""

from __future__ import annotations

from datetime import datetime, timedelta

import pytest
from fastapi.testclient import TestClient

from observability.model import ErrorLog, Run, Traffic
from observability.settings import App

from .conftest import FakeSource, deploy_row, now


def ago(**delta: float) -> str:
    return (now() - timedelta(**delta)).strftime("%Y-%m-%dT%H:%M:%SZ")


def quiet(source: FakeSource) -> None:
    """No job failing and no error logged."""
    source.runs = lambda app: []  # type: ignore[method-assign]
    source.errors = lambda since, project: ErrorLog([], truncated=False)  # type: ignore[method-assign]


def health_tile(client: TestClient) -> str:
    page = client.get("/").text
    return page.split('href="/apps/health"')[1].split("</a>")[0]


@pytest.mark.parametrize("path", ["/", "/errors", "/apps/health", "/apps/health/errors"])
def test_an_error_read_that_found_nothing_but_stopped_short_is_not_all_clear(
    client: TestClient, source: FakeSource, path: str
) -> None:
    quiet(source)
    source.errors = lambda since, project: ErrorLog([], truncated=True)  # type: ignore[method-assign]
    page = client.get(path).text
    assert "No errors logged" not in page
    assert ">ok<" not in page
    assert "incomplete" in page or "Not every" in page


def test_the_badge_says_when_the_error_count_is_a_minimum(
    client: TestClient, source: FakeSource
) -> None:
    quiet(source)
    lines = source.__class__().errors(now(), None).lines
    source.errors = lambda since, project: ErrorLog(lines, truncated=True)  # type: ignore[method-assign]
    assert ">1+ errors<" in health_tile(client)


@pytest.mark.parametrize("path", ["/deploys", "/apps/health/deploys"])
def test_a_deploy_read_that_stopped_short_says_so(
    client: TestClient, source: FakeSource, path: str
) -> None:
    source.cut = True
    assert "older deploys are missing" in client.get(path).text


@pytest.mark.parametrize(("slow", "status"), [(100, "budget spent"), (40, "SLO at risk")])
def test_the_badge_includes_the_slos(
    client: TestClient, source: FakeSource, slow: int, status: str
) -> None:
    quiet(source)

    def requests(app: App, since: datetime) -> Traffic:
        buckets = [(0.0, 500.0, 1000 - slow), (1500.0, 2000.0, slow)]
        return Traffic({now().date(): {"2xx": 1000}}, buckets)

    source.requests = requests  # type: ignore[method-assign]
    tile = health_tile(client)
    assert f">{status}<" in tile
    assert ">ok<" not in tile


def test_a_failed_deploy_does_not_take_the_headline_from_the_running_version(
    client: TestClient, source: FakeSource
) -> None:
    source.rows = [
        deploy_row(Version="v1.0.0", TimeGenerated=ago(hours=5)),
        deploy_row(Version="v2.0.0", Outcome="rolled_back", TimeGenerated=ago(hours=1)),
    ]
    tile = health_tile(client)
    assert '<div class="value">v1.0.0</div>' in tile
    assert "Deployed 5h ago" in tile
    assert "v2.0.0 rolled back 1h ago" in tile


def test_the_tile_names_a_failing_job_as_failing(client: TestClient) -> None:
    assert "health-backup failing" in health_tile(client)


def test_every_jobs_latest_run_shows_failing_first_and_a_cut_is_said(
    client: TestClient, source: FakeSource
) -> None:
    def run(job: str, number: int, status: str = "succeeded") -> Run:
        return Run(job, f"{job}-n{number:02}", status, now() - timedelta(hours=number), 1.0)

    noisy = [run("health-noisy", n) for n in range(1, 31)]
    rows = [*noisy, run("health-weekly", 100), run("health-broken", 200, "failed")]
    source.runs = lambda app: rows if app.repo == "health" else []  # type: ignore[method-assign]
    page = client.get("/apps/health/jobs").text
    assert "health-weekly-n100" in page
    assert page.index("health-broken-n200") < page.index("health-noisy-n01")
    assert "9 older runs not shown" in page


def test_a_deploy_list_says_what_it_leaves_out(client: TestClient, source: FakeSource) -> None:
    source.rows = [deploy_row(TimeGenerated=ago(hours=n)) for n in range(1, 54)]
    assert "3 older deploys not shown" in client.get("/deploys").text


def test_deploy_rows_use_the_apps_title(client: TestClient, source: FakeSource) -> None:
    source.rows = [deploy_row("gcp-observability")]
    assert 'class="what wraps">Observability <small>' in client.get("/deploys").text


def test_an_apps_page_is_tiles_that_open_its_own_pages(client: TestClient) -> None:
    page = client.get("/apps/health").text
    for view in ("deploys", "jobs", "errors", "requests"):
        assert f'<a class="card nav-tile" href="/apps/health/{view}">' in page
        assert client.get(f"/apps/health/{view}").status_code == 200


@pytest.mark.parametrize("path", ["/apps/nope", "/apps/nope/jobs", "/apps/health/nope"])
def test_an_unknown_app_page_is_a_page_with_a_way_back(client: TestClient, path: str) -> None:
    response = client.get(path)
    assert response.status_code == 404
    assert response.headers["content-type"].startswith("text/html")
    assert '<a href="/">' in response.text
