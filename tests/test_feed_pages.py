"""The costs, platform, security and delivery pages."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from observability.model import FeedRun

from .conftest import FakeSource, cost_row, deploy_row, feed_run, finding, stamp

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
        (
            "vulnerabilities",
            "security findings",
            ["/security", "/security/health", "/delivery", "/delivery/fixes"],
        ),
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


def tile(page: str, path: str) -> str:
    return page.split(f'href="{path}"')[1].split("</a>")[0]


def off(source_name: str, repo: str = "health") -> dict[str, object]:
    return finding(Repo=repo, Tool="off", RuleId=source_name, Severity="", CveId="")


@pytest.mark.parametrize("path", ["/security", "/security/health"])
def test_a_partly_scanned_repo_says_what_is_off_and_isnt_clean(
    client: TestClient, source: FakeSource, path: str
) -> None:
    source.feeds["vulnerabilities"] = feed_run([off("code scanning")])
    page = client.get(path).text
    assert "partly scanned" in page and "code scanning is off" in page
    assert ">clean<" not in page and "No open findings" not in page
    assert "No open code scanning" not in page


def test_old_releases_and_month_ends_arent_shown_as_a_zero_month(
    client: TestClient, source: FakeSource
) -> None:
    source.feeds["costs"] = feed_run([cost_row(days_ago=45)])
    for path in ("/", "/costs"):
        page = client.get(path).text
        assert "£0.00 so far" not in page and "0% used" not in page
    assert "No cost data" in tile(client.get("/").text, "/costs")


@pytest.mark.parametrize(
    ("feed", "shown"), [("delivery", "Unavailable"), ("vulnerabilities", "unavailable")]
)
def test_a_failed_read_on_delivery_is_unavailable_and_not_no_data(
    client: TestClient, source: FakeSource, feed: str, shown: str
) -> None:
    source.refuse = {f"feed:{feed}"}
    for path in ("/delivery", "/delivery/fixes"):
        page = client.get(path).text
        assert shown in page or "Couldn't read" in page, path
        assert "no data" not in page.lower(), path


def test_the_security_tile_counts_a_vulnerability_once(
    client: TestClient, source: FakeSource
) -> None:
    source.feeds["vulnerabilities"] = feed_run(
        [finding(Location="a"), finding(Location="b"), finding(CveId="CVE-2", Severity="low")]
    )
    assert '<div class="value">1</div>' in tile(client.get("/").text, "/security")


def test_the_security_tile_doesnt_show_zero_for_what_it_didnt_scan(
    client: TestClient, source: FakeSource
) -> None:
    source.feeds["vulnerabilities"] = feed_run([off("Dependabot")])
    shown = tile(client.get("/").text, "/security")
    assert "Not fully scanned" in shown and '<div class="value">0</div>' not in shown


def test_the_security_tile_marks_a_count_that_isnt_the_whole(
    client: TestClient, source: FakeSource
) -> None:
    source.feeds["vulnerabilities"] = feed_run([finding(), off("Dependabot", "gcp-landingzone")])
    shown = tile(client.get("/").text, "/security")
    assert '<div class="value">1</div>' in shown and "not fully scanned" in shown


def test_the_security_tile_of_an_old_run_is_marked_and_shows_no_zero(
    client: TestClient, source: FakeSource
) -> None:
    source.feeds["vulnerabilities"] = feed_run([finding(Severity="low")], age_hours=40)
    shown = tile(client.get("/").text, "/security")
    assert "stale" in shown and '<div class="value">0</div>' not in shown


@pytest.mark.parametrize(
    ("page", "path"),
    [("/", "/costs"), ("/", "/delivery"), ("/apps/health", "/apps/health/costs")],
)
def test_a_tile_of_an_old_run_is_marked_stale(
    client: TestClient, source: FakeSource, page: str, path: str
) -> None:
    for name, run in source.feeds.items():
        source.feeds[name] = feed_run(run.rows, age_hours=40)
    assert "stale" in tile(client.get(page).text, path)


def test_an_app_with_no_cost_rows_is_told_apart_from_a_feed_with_none(
    client: TestClient, source: FakeSource
) -> None:
    source.feeds["costs"] = feed_run([cost_row(Project="jaywithers-platform")])
    page = client.get("/apps/health/costs").text
    assert "nothing for this app" in page and "has recorded none" not in page
    assert "Nothing recorded for it" in client.get("/apps/health").text


def test_a_cost_run_with_no_rows_is_not_about_one_app(
    client: TestClient, source: FakeSource
) -> None:
    source.feeds["costs"] = feed_run([])
    page = client.get("/apps/health/costs").text
    assert "has recorded none" in page and "nothing for this app" not in page


def test_a_checks_log_cut_short_doesnt_call_a_feed_silent(
    client: TestClient, source: FakeSource
) -> None:
    source.cut = True
    page = client.get("/platform/checks").text
    assert "not reporting" not in page
    assert page.count("not read") >= 2 and "Not every entry could be read" in page


@pytest.mark.parametrize(
    ("outcome", "said"), [("success", "none failed"), ("failed", "none fixed")]
)
def test_time_to_fix_tells_no_failure_from_one_not_yet_fixed(
    client: TestClient, source: FakeSource, outcome: str, said: str
) -> None:
    source.rows = [deploy_row(Outcome=outcome)]
    assert said in tile(client.get("/delivery").text, "/delivery/fixes")


def test_one_of_a_thing_reads_as_one(client: TestClient, source: FakeSource) -> None:
    source.checks = [{**source.checks[0], "Status": "failed"}]
    source.checks += [
        {**source.checks[0], "Kind": kind, "Status": "ok"}
        for kind in ("vuln-feed", "delivery-feed")
    ]
    assert "feed needs a look" in tile(client.get("/").text, "/platform")


def test_one_waiting_finding_reads_as_one(client: TestClient, source: FakeSource) -> None:
    source.feeds["vulnerabilities"] = feed_run([finding(Fixable=False)])
    assert "1 more critical or high has no upstream fix" in client.get("/delivery/fixes").text


@pytest.mark.parametrize(("before", "said"), [(5.0, "less than"), (0.5, "more than")])
def test_the_change_in_spend_is_put_in_words(
    client: TestClient, source: FakeSource, before: float, said: str
) -> None:
    source.feeds["costs"] = feed_run([cost_row(), cost_row(days_ago=40, Cost=before), cost_row(70)])
    assert f"{said} the previous 30 days" in client.get("/costs").text
