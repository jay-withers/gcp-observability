"""What shipped, and how long failures took to fix."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from observability import delivery
from observability.model import Deploy

NOW = datetime(2026, 12, 14, 12, tzinfo=UTC)


def deploy(
    version: str, days: int, outcome: str = "success", repo: str = "health", previous: str = ""
) -> Deploy:
    when = NOW - timedelta(days=days)
    url = f"https://github.com/jay-withers/{repo}/actions/runs/1"
    return Deploy(when, repo, repo, version, previous, outcome, "manual", None, "", url)


def merged(
    version: str, released: int | None, repo: str = "health", kind: str = "feat", name: str = ""
) -> dict:
    at = None if released is None else (NOW - timedelta(days=released)).isoformat()
    return {
        "Repo": repo,
        "Kind": kind,
        "Summary": name or version,
        "Version": version,
        "HappenedAt": (NOW - timedelta(days=released or 1)).isoformat(),
        "ReleasedAt": at,
        "Url": "",
    }


def shipped(rows: list[dict], deploys: list[Deploy] | None) -> dict[str, object]:
    view = delivery.shipped(rows, deploys, NOW)
    return {
        c.summary: c.waiting or (c.shipped and (NOW - c.shipped).days)
        for repo in view.repos
        for c in repo.changes
    }


def test_an_apps_change_ships_with_the_deploy_that_includes_it() -> None:
    deploys = [deploy("v1.1.0", 10), deploy("v1.2.0", 3, "failed"), deploy("v1.3.0", 2)]
    rows = [
        merged("v1.2.0", 5),
        merged("v1.4.0", 1),
        merged("", None, name="unreleased"),
        merged("", 4, name="no image change"),
        merged("v1.0.0", 20),
    ]
    assert shipped(rows, deploys) == {
        "v1.2.0": 2,
        "v1.4.0": "not live yet",
        "unreleased": "not live yet",
        "no image change": 4,
        "v1.0.0": 20,
    }


def test_a_release_older_than_the_deploy_log_isnt_called_not_live() -> None:
    assert shipped([merged("v1.0.0", 40), merged("v1.1.0", 3)], []) == {
        "v1.0.0": 40,
        "v1.1.0": "not live yet",
    }


def test_a_repo_that_is_no_app_ships_on_release() -> None:
    rows = [merged("v2.0.0", 3, repo="gcp-landingzone")]
    assert shipped(rows, [deploy("v1.0.0", 1)]) == {"v2.0.0": 3}


def test_renovate_is_counted_and_not_listed() -> None:
    view = delivery.shipped([merged("v1.0.0", 3, kind="renovate"), merged("v1.0.0", 3)], None, NOW)
    assert view.renovate == 1
    assert [c.summary for c in view.repos[0].changes] == ["v1.0.0"]
    assert (view.features, view.fixes, view.waiting) == (1, 0, None)
    assert sum(view.weekly_features) == 1


def test_failures_in_a_row_are_one_repair() -> None:
    deploys = [
        deploy("v1", 9),
        deploy("v2", 8, "failed"),
        deploy("v3", 7, "rolled_back"),
        deploy("v4", 6),
        deploy("v5", 2, "failed"),
    ]
    repairs = delivery.deploy_repairs(deploys)
    assert [r.length(NOW).days for r in repairs.fixed] == [2]
    assert [r.length(NOW).days for r in repairs.open] == [2]
    assert repairs.typical == timedelta(days=2)


def test_a_long_repair_is_said_in_days() -> None:
    assert delivery.format_length(timedelta(minutes=42)) == "42m 00s"
    assert delivery.format_length(timedelta(hours=47)) == "47h 00m"
    assert delivery.format_length(timedelta(days=9, hours=5)) == "9 days"


@pytest.mark.parametrize("outcome", ["failed", "rolled_back"])
def test_a_failed_first_deploy_doesnt_mark_older_releases_as_shipped(outcome: str) -> None:
    deploys = [deploy("v1.5.0", 10, outcome, previous="v1.0.0"), deploy("v1.6.0", 2)]
    rows = [merged("v1.2.0", 12), merged("v1.0.0", 20)]
    # v1.2.0 was never deployed by itself: it went out with v1.6.0.
    assert shipped(rows, deploys) == {"v1.2.0": 2, "v1.0.0": 20}
    assert shipped(rows, deploys[:1]) == {"v1.2.0": "not live yet", "v1.0.0": 20}


def test_what_the_first_good_deploy_replaced_had_already_shipped() -> None:
    deploys = [deploy("v1.5.0", 5, previous="v1.2.0")]
    rows = [merged("v1.2.0", 9), merged("v1.3.0", 8)]
    assert shipped(rows, deploys) == {"v1.2.0": 9, "v1.3.0": 5}
