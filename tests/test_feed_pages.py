"""The costs, platform, security and delivery pages."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from observability.model import FeedRun

from .conftest import FakeSource, cost_row, feed_run, finding, stamp

NO_RUN = FeedRun([], None, "")
PAGES = ["/costs", "/platform", "/security", "/delivery"]
SUB_PAGES = [
    "/apps/health/costs",
    "/platform/checks",
    "/platform/costs",
    "/platform/errors",
    "/security/health",
    "/delivery/shipped",
    "/delivery/fixes",
]


def test_the_overview_links_each_view(client: TestClient) -> None:
    page = client.get("/").text
    for path in PAGES:
        assert f'href="{path}"' in page


def test_costs_show_the_months_spend_and_where_it_went(client: TestClient) -> None:
    page = client.get("/costs").text
    for shown in ("£1.75", "Cloud Run", "Artifact Registry", "Health", "jaywithers-platform"):
        assert shown in page, shown


def test_an_apps_and_the_platforms_costs_are_only_their_own(client: TestClient) -> None:
    app = client.get("/apps/health/costs").text
    assert "£1.25" in app and "Artifact Registry" not in app
    platform = client.get("/platform/costs").text
    assert "Artifact Registry" in platform and "Cloud Run" not in platform


@pytest.mark.parametrize(
    "path", ["/", "/costs", "/apps/health/costs", "/platform/costs", "/platform"]
)
@pytest.mark.parametrize("run", [NO_RUN, feed_run([])], ids=["no run", "empty run"])
def test_no_cost_data_is_said_and_never_shown_as_zero(
    client: TestClient, source: FakeSource, path: str, run: FeedRun
) -> None:
    source.feeds["costs"] = run
    page = client.get(path).text
    assert "No cost data" in page or "No billing data" in page
    assert "£0" not in page


@pytest.mark.parametrize(
    ("feed", "said", "paths"),
    [
        ("costs", "costs", ["/costs", "/apps/health/costs", "/platform/costs"]),
        ("vulnerabilities", "security findings", ["/security", "/security/health"]),
        ("delivery", "delivery feed", ["/delivery", "/delivery/shipped", "/delivery/fixes"]),
    ],
)
def test_a_refused_feed_says_so(
    client: TestClient, source: FakeSource, feed: str, said: str, paths: list[str]
) -> None:
    source.refuse = {f"feed:{feed}"}
    for path in paths:
        response = client.get(path)
        assert response.status_code == 200
        assert f"Couldn't read the {said}" in response.text, path
    assert client.get("/").status_code == 200


@pytest.mark.parametrize("path", PAGES + SUB_PAGES)
def test_every_page_renders_when_everything_is_refused(
    client: TestClient, source: FakeSource, path: str
) -> None:
    source.refuse = {"feed:costs", "feed:vulnerabilities", "feed:delivery", "ops", "errors"}
    source.refuse |= {"deploys"}
    response = client.get(path)
    assert response.status_code == 200
    assert "unavailable" in response.text or "Couldn't read" in response.text


@pytest.mark.parametrize("path", ["/security", "/security/health", "/delivery"])
def test_an_old_run_is_said_to_be_stale(client: TestClient, source: FakeSource, path: str) -> None:
    for name, run in source.feeds.items():
        source.feeds[name] = feed_run(run.rows, age_hours=40)
    assert "Stale" in client.get(path).text


def test_a_repos_page_lists_its_findings(client: TestClient) -> None:
    assert 'href="/security/health"' in client.get("/security").text
    page = client.get("/security/health").text
    assert "CVE-2026-1111" in page and "libexpat" in page


def test_a_repo_the_feed_never_read_is_not_found(client: TestClient) -> None:
    assert client.get("/security/nope").status_code == 404


def test_no_security_run_is_no_data_and_not_clean(client: TestClient, source: FakeSource) -> None:
    source.feeds["vulnerabilities"] = NO_RUN
    for path in ("/security", "/security/health", "/"):
        page = client.get(path).text
        assert "No security findings read" in page or "No data" in page
        assert "to act on</div>" not in page
        assert "No open findings" not in page


def test_delivery_shows_what_shipped(client: TestClient) -> None:
    assert "feat: log a swim" in client.get("/delivery/shipped").text


def test_the_checks_show_each_feed_and_say_which_are_silent(
    client: TestClient, source: FakeSource
) -> None:
    page = client.get("/platform/checks").text
    assert "Cost feed" in page and "Read and recorded." in page
    assert page.count("not reporting") == 2
    source.checks[0]["TimeGenerated"] = stamp(hours=40)
    assert "overdue" in client.get("/platform/checks").text


def test_a_check_from_another_repos_run_is_ignored(client: TestClient, source: FakeSource) -> None:
    source.checks[0]["RunUrl"] = "https://github.com/jay-withers/health/actions/runs/8"
    assert "Read and recorded." not in client.get("/platform/checks").text


def test_a_findings_text_is_escaped(client: TestClient, source: FakeSource) -> None:
    source.feeds["vulnerabilities"] = feed_run([finding(Summary="<script>x</script>")])
    assert "<script>x</script>" not in client.get("/security/health").text


def test_the_overview_counts_only_what_needs_acting_on(
    client: TestClient, source: FakeSource
) -> None:
    source.feeds["vulnerabilities"] = feed_run([finding(), finding(Fixable=False)])
    tile = client.get("/").text.split('href="/security"')[1].split("</a>")[0]
    assert '<div class="value">1</div>' in tile


def test_a_cost_in_a_project_no_app_owns_is_still_named(
    client: TestClient, source: FakeSource
) -> None:
    source.feeds["costs"] = feed_run([cost_row(Project="")])
    assert "(no project)" in client.get("/platform/costs").text


def test_the_platforms_errors_are_those_of_no_app(client: TestClient) -> None:
    page = client.get("/platform/errors").text
    assert "ERROR pull" in page and "garmin sync exploded" not in page
