"""What a person does with the dashboard, in a real browser."""

from __future__ import annotations

import pytest
from playwright.sync_api import Page, expect

from .conftest import LIBRARY

# The autouse console check catches CSP and script errors.
PAGES = [
    "/",
    "/apps/health",
    "/apps/gcp-observability",
    "/deploys",
    "/jobs",
    "/errors",
    "/requests",
]


def test_a_page_without_a_session_goes_to_login(page: Page) -> None:
    page.goto("/jobs")
    assert page.url.endswith("/login")


@pytest.mark.parametrize("path", PAGES)
def test_every_page_renders_cleanly(signed_in: Page, path: str) -> None:
    response = signed_in.goto(path)
    assert response is not None and response.status == 200
    expect(signed_in.locator("h1")).to_be_visible()
    # No page may be wider than the screen.
    overflow = signed_in.evaluate("document.documentElement.scrollWidth - window.innerWidth")
    assert overflow <= 0


def test_a_tile_opens_its_apps_page(signed_in: Page) -> None:
    signed_in.set_viewport_size({"width": 390, "height": 800})
    signed_in.goto("/")
    signed_in.click('a.nav-tile[href="/apps/health"]')
    expect(signed_in.locator("h1")).to_have_text("Health")
    overflow = signed_in.evaluate("document.documentElement.scrollWidth - window.innerWidth")
    assert overflow <= 0


@pytest.mark.parametrize("path", ["/apps/health", "/deploys", "/requests"])
def test_the_charts_draw(signed_in: Page, path: str) -> None:
    if not LIBRARY.is_file():
        pytest.skip("no chart library: `make vendor` fetches it")
    signed_in.goto(path)
    expect(signed_in.locator("[data-chart] svg").first).to_be_visible()
