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
    "/apps/health/deploys",
    "/apps/health/jobs",
    "/apps/health/errors",
    "/apps/health/requests",
    "/deploys",
    "/jobs",
    "/errors",
    "/requests",
    "/costs",
    "/apps/health/costs",
    "/platform",
    "/platform/checks",
    "/platform/costs",
    "/platform/errors",
    "/security",
    "/security/health",
    "/delivery",
    "/delivery/shipped",
    "/delivery/fixes",
]


def test_a_page_without_a_session_goes_to_login(page: Page) -> None:
    page.goto("/jobs")
    assert page.url.endswith("/login")


@pytest.mark.parametrize("width", [320, 1280])
def test_the_google_button_signs_someone_in(
    page: Page, google_url: str, console_errors: list[str], width: int
) -> None:
    page.set_viewport_size({"width": width, "height": 700})
    page.goto(f"{google_url}/login")
    button = page.get_by_role("link", name="Sign in with Google")
    google, passcode = button.bounding_box(), page.get_by_label("Passcode").bounding_box()
    assert google and passcode
    assert google["y"] + google["height"] < passcode["y"]
    assert google["height"] >= 44 and google["width"] == passcode["width"]
    assert page.evaluate("document.documentElement.scrollWidth - window.innerWidth") <= 0
    button.click()
    expect(page.locator("h1")).to_be_visible()
    assert page.url == f"{google_url}/"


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


@pytest.mark.parametrize(
    "path", ["/apps/health/requests", "/deploys", "/requests", "/costs", "/delivery/shipped"]
)
def test_the_charts_draw(signed_in: Page, path: str) -> None:
    if not LIBRARY.is_file():
        pytest.skip("no chart library: `make vendor` fetches it")
    signed_in.goto(path)
    expect(signed_in.locator("[data-chart] svg").first).to_be_visible()


# Records what the charts are asked to draw, in place of the library.
STUB = """window.drawn = [];
window.echarts = { init: () => ({
  setOption: (o) => window.drawn.push(o), resize() {}, dispose() {} }) };"""


def test_an_empty_day_draws_no_bar_border_over_the_baseline(signed_in: Page) -> None:
    if not LIBRARY.is_file():
        pytest.skip("no chart library: `make vendor` fetches it")
    signed_in.route(
        "**/vendor/echarts.min.js",
        lambda route: route.fulfill(body=STUB, content_type="text/javascript"),
    )
    signed_in.goto("/deploys")
    empty = signed_in.evaluate(
        """() => window.drawn.flatMap((o) => o.series.flatMap((s) => s.data
             .filter((d) => (d.value ?? d) === 0)
             .map((d) => (d.itemStyle ?? s.itemStyle).borderWidth)))"""
    )
    assert empty and set(empty) == {0}


def test_the_spend_axis_names_its_currency(signed_in: Page) -> None:
    if not LIBRARY.is_file():
        pytest.skip("no chart library: `make vendor` fetches it")
    signed_in.route(
        "**/vendor/echarts.min.js",
        lambda route: route.fulfill(body=STUB, content_type="text/javascript"),
    )
    signed_in.goto("/costs")
    label = signed_in.evaluate("window.drawn[0].yAxis.axisLabel.formatter(0.5)")
    assert label == "£0.5"
