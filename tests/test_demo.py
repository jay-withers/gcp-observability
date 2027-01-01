"""With no Google credentials the app serves made-up data, behind the same gate."""

from __future__ import annotations

import google.auth
import pytest
from fastapi.testclient import TestClient

from observability.api.main import create_app

from .conftest import clear_caches, sign_in
from .test_feed_pages import PAGES as FEED_PAGES
from .test_feed_pages import SUB_PAGES
from .test_pages import APP_PAGES, PAGES


@pytest.fixture
def demo(monkeypatch: pytest.MonkeyPatch) -> TestClient:
    def refuse(*_args: object, **_kwargs: object) -> None:
        raise AssertionError("demo mode looked for credentials")

    monkeypatch.setattr(google.auth, "default", refuse)
    monkeypatch.setenv("DEMO", "true")
    clear_caches()
    return TestClient(create_app(), base_url="https://testserver")


@pytest.mark.parametrize("path", PAGES + APP_PAGES + FEED_PAGES + SUB_PAGES)
def test_every_page_renders_demo_data_behind_the_passcode(demo: TestClient, path: str) -> None:
    assert demo.get(path, follow_redirects=False).status_code == 303
    response = sign_in(demo).get(path)
    assert response.status_code == 200
    assert "Demo data" in response.text
    assert "Couldn't read" not in response.text


def test_demo_data_covers_every_section(demo: TestClient) -> None:
    sign_in(demo)
    page = "".join(demo.get(path).text for path in ("/apps/health", *APP_PAGES))
    for empty in ("No successful", "No deploys", "No job runs", "No errors", "No requests"):
        assert empty not in page


def test_demo_data_covers_every_feed_page(demo: TestClient) -> None:
    sign_in(demo)
    page = "".join(demo.get(path).text for path in (*FEED_PAGES, *SUB_PAGES))
    for empty in (
        "No billing data",
        "No security findings read",
        "No data<",
        "No data:",
        "not reporting",
    ):
        assert empty not in page


def test_no_project_means_demo_data() -> None:
    client = TestClient(create_app(), base_url="https://testserver")
    assert "Demo data" in sign_in(client).get("/").text
