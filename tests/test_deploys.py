"""Which `deployments` rows are believed, and how they read."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from observability.deploys import trusted

from .conftest import FakeSource, deploy_row

RUN = "https://github.com/jay-withers/health/actions/runs/42"


@pytest.mark.parametrize("url", [RUN, f"{RUN}/attempts/2"])
def test_a_run_of_the_named_repo_is_believed(url: str) -> None:
    [deploy] = trusted([deploy_row(RunUrl=url)])
    assert (deploy.repo, deploy.version, deploy.commit) == ("health", "v1.2.3", "0123456")
    assert deploy.lead_seconds == 600


@pytest.mark.parametrize(
    "changes",
    [
        {"RunUrl": ""},
        {"RunUrl": None},
        {"RunUrl": "https://github.com/jay-withers/finances/actions/runs/42"},
        {"RunUrl": "https://github.com/someone-else/health/actions/runs/42"},
        {"RunUrl": "https://github.com/jay-withers/health-fork/actions/runs/42"},
        {"RunUrl": "http://github.com/jay-withers/health/actions/runs/42"},
        {"RunUrl": "https://evil.example/https://github.com/jay-withers/health/actions/runs/42"},
        {"RunUrl": f"{RUN}/../../../../evil/repo"},
        {"RunUrl": f"{RUN}?x=1"},
        {"RunUrl": f"{RUN}\n"},
        {"RunUrl": "https://github.com/jay-withers/health/pull/42"},
        {"Repo": ""},
        {"Repo": None},
        {"Repo": "..", "RunUrl": "https://github.com/jay-withers/../actions/runs/42"},
    ],
)
def test_a_row_without_a_run_of_the_repo_it_names_is_not_believed(
    changes: dict[str, object],
) -> None:
    assert trusted([deploy_row(**changes)]) == []


def test_a_row_with_no_readable_time_is_dropped() -> None:
    assert trusted([deploy_row(TimeGenerated="soon")]) == []


def test_missing_fields_read_as_unknown_not_as_an_error() -> None:
    [deploy] = trusted([deploy_row(Outcome=None, Trigger=None, LeadTimeSec=None, App=None)])
    assert (deploy.outcome, deploy.trigger, deploy.lead_seconds, deploy.app) == (
        "unknown",
        "unknown",
        None,
        "health",
    )


@pytest.mark.parametrize("path", ["/deploys", "/apps/health", "/"])
def test_a_forged_row_is_not_shown(client: TestClient, source: FakeSource, path: str) -> None:
    source.rows = [
        deploy_row(),
        deploy_row(Version="v6.6.6", RunUrl="https://github.com/evil/health/actions/runs/1"),
    ]
    page = client.get(path).text
    assert "v1.2.3" in page
    assert "v6.6.6" not in page
