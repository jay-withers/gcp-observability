"""What each page shows."""

from __future__ import annotations

from datetime import datetime

import pytest
from fastapi.testclient import TestClient

from observability.model import ErrorLog
from observability.settings import App
from observability.sources import Refused

from .conftest import FakeSource, deploy_row

PAGES = [
    "/",
    "/apps/health",
    "/apps/gcp-observability",
    "/deploys",
    "/jobs",
    "/errors",
    "/requests",
]

# What each source call is called when it is refused, and the pages that make it.
REFUSALS = {
    "deploys": ("deploy events", ["/apps/health", "/deploys"]),
    "revisions": ("Cloud Run revisions", ["/apps/health", "/deploys"]),
    "runs": ("job runs", ["/apps/health", "/jobs"]),
    "errors": ("error logs", ["/apps/health", "/errors"]),
    "requests": ("request metrics", ["/apps/health", "/requests"]),
}


def test_the_overview_has_a_tile_per_app_and_per_view(client: TestClient) -> None:
    page = client.get("/").text
    for path in PAGES[1:]:
        assert f'href="{path}"' in page


def test_an_apps_page_shows_its_deploy_runs_errors_and_request_figures(
    client: TestClient,
) -> None:
    page = client.get("/apps/health").text
    assert "v1.2.3" in page  # the latest deploy
    assert "health-00007-abc" in page  # and revision
    assert "health-backup-fail1" in page
    assert "garmin sync exploded" in page
    assert "1,000" in page  # requests
    assert "1.00%" in page  # error rate


def test_an_apps_page_shows_only_its_own_rows(client: TestClient, source: FakeSource) -> None:
    source.rows = [deploy_row(), deploy_row("gcp-observability", Version="v0.4.4")]
    page = client.get("/apps/gcp-observability").text
    assert "v0.4.4" in page
    assert "v1.2.3" not in page
    assert "garmin sync exploded" not in page
    assert "health-backup-fail1" not in page


def test_an_unknown_app_is_not_found(client: TestClient) -> None:
    assert client.get("/apps/nope").status_code == 404


@pytest.mark.parametrize("path", PAGES)
def test_every_page_renders_when_everything_is_refused(
    client: TestClient, source: FakeSource, path: str
) -> None:
    source.refuse = set(REFUSALS)
    response = client.get(path)
    assert response.status_code == 200
    assert "unavailable" in response.text or "Couldn't read" in response.text


@pytest.mark.parametrize("refused", REFUSALS)
def test_a_refused_source_says_so_and_the_other_sections_still_show(
    client: TestClient, source: FakeSource, refused: str
) -> None:
    source.refuse = {refused}
    said, pages = REFUSALS[refused]
    for path in pages:
        response = client.get(path)
        assert response.status_code == 200, path
        assert f"Couldn't read the {said}" in response.text, path
        for other, (phrase, _) in REFUSALS.items():
            if other != refused:
                assert f"Couldn't read the {phrase}" not in response.text, path
    app_page = client.get("/apps/health").text
    shown = {
        "deploys": "v1.2.3",
        "revisions": "health-00007-abc",
        "runs": "health-backup-fail1",
        "errors": "garmin sync exploded",
        "requests": "1.00%",
    }
    for name, text in shown.items():
        assert (text in app_page) is (name != refused), name


def test_a_surprise_from_a_source_is_not_a_500(client: TestClient, source: FakeSource) -> None:
    def broken(*_args: object) -> None:
        raise KeyError("unexpected shape")

    source.runs = broken  # type: ignore[method-assign,assignment]
    response = client.get("/jobs")
    assert response.status_code == 200
    assert "Couldn't read the job runs" in response.text


def test_the_release_shows_beside_the_name_once_signed_in(
    anonymous: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    from .conftest import sign_in

    monkeypatch.setenv("IMAGE_TAG", " v3.1.4 ")
    assert "v3.1.4" not in anonymous.get("/login").text
    assert '<span class="version">v3.1.4</span>' in sign_in(anonymous).get("/").text


def test_the_chart_scripts_are_only_asked_for_when_the_library_is_there(
    monkeypatch: pytest.MonkeyPatch, tmp_path, source: FakeSource
) -> None:
    from fastapi.testclient import TestClient

    from observability.api.main import create_app

    from .conftest import clear_caches, sign_in

    monkeypatch.setenv("VENDOR_DIR", str(tmp_path / "vendor"))
    clear_caches()
    client = sign_in(TestClient(create_app(source), base_url="https://testserver"))
    assert "echarts.min.js" not in client.get("/requests").text
    (tmp_path / "vendor").mkdir()
    (tmp_path / "vendor" / "echarts.min.js").write_text("// library")
    assert "echarts.min.js" in client.get("/requests").text
    assert client.get("/vendor/echarts.min.js").status_code == 200


@pytest.mark.parametrize(
    ("method", "said"), [("runs", "Jobs unavailable"), ("requests", "Requests unavailable")]
)
def test_the_overview_never_totals_only_the_apps_it_could_read(
    client: TestClient, source: FakeSource, method: str, said: str
) -> None:
    read = getattr(source, method)

    def refuse_health(app: App, *args: object) -> object:
        if app.repo == "health":
            raise Refused("403")
        return read(app, *args)

    setattr(source, method, refuse_health)
    assert said in client.get("/").text


def test_a_noisy_project_cannot_hide_another_apps_errors(
    client: TestClient, source: FakeSource
) -> None:
    read = source.errors

    def capped(since: datetime, project: str | None) -> ErrorLog:
        # The estate-wide read is full of someone else's lines.
        return ErrorLog([], truncated=True) if project is None else read(since, project)

    source.errors = capped  # type: ignore[method-assign]
    assert "1 error line" in client.get("/").text
