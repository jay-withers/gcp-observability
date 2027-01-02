"""Successful deploys, as they are recorded in Sentry."""

from __future__ import annotations

from typing import Any
from urllib.parse import unquote

import pytest

from observability.feeds.__main__ import main
from observability.feeds.http import Response

from .fake_actions import ENV, TOKEN, a_deploy, a_job, a_repo, a_run, actions, refusal
from .fake_api import FakeApi, answer

ORG = "https://de.sentry.io/api/0/organizations/jaywithers/releases/"


class Sentry(FakeApi):
    """Keeps releases, and lists only the last deploy added to each, as Sentry does."""

    def __init__(self, routes: dict[str, Any]) -> None:
        super().__init__(routes)
        self.releases: dict[str, list[str]] = {}
        self.deploys: list[dict[str, Any]] = []
        self.refuses: Response | None = None

    def __call__(self, method: str, url: str, **options: Any) -> Response:
        if not url.startswith(ORG):
            return super().__call__(method, url, **options)
        self.sent.append((method, url, options.get("body")))
        if self.refuses:
            return self.refuses
        assert options["token"] == TOKEN
        body = options.get("body") or {}
        if url == ORG:
            self.releases[body["version"]] = body["projects"]
            return answer({}, 201)
        encoded, _, rest = url.removeprefix(ORG).partition("/")
        assert (rest, "@" in encoded) == ("deploys/", False)
        version = unquote(encoded)
        if version not in self.releases:
            return answer({}, 404)
        if method == "POST":
            self.deploys.append({"version": version} | body)
            return answer({}, 201)
        return answer([d for d in self.deploys if d["version"] == version][-1:])


def record(sentry: Sentry, code: int = 0) -> list[dict[str, Any]]:
    assert main(["releases"], ENV | {"SENTRY_RELEASE_TOKEN": TOKEN}, sentry) == code
    return sentry.deploys


MERGED = a_run(conclusion="success")
JOBS = [a_job("tag / Tag"), *a_deploy()]


def test_a_successful_deploy_is_a_release_of_its_app() -> None:
    sentry = Sentry(actions([MERGED], JOBS))
    assert record(sentry) == [
        {
            "version": "finances@v1.3.0",
            "projects": ["finances"],
            "environment": "dev",
            "url": "https://github.com/jay-withers/finances/actions/runs/7/attempts/1",
            "dateStarted": "2027-01-02T11:49:00Z",
            "dateFinished": "2027-01-02T11:51:00Z",
        }
    ]
    assert sentry.releases == {"finances@v1.3.0": ["finances"]}


def without_step(jobs: list[dict[str, Any]], name: str) -> list[dict[str, Any]]:
    """The same jobs, with one step skipped in an otherwise green job."""
    return [
        job
        | {
            "steps": [
                s | ({"conclusion": "skipped"} if s["name"] == name else {}) for s in job["steps"]
            ]
        }
        for job in jobs
    ]


@pytest.mark.parametrize(
    "jobs",
    [
        # Nothing to publish.
        [a_job("tag / Tag"), a_job("publish", "skipped")],
        # Held for a person.
        [a_job("publish / deploy / Gate (dev)"), a_job("publish / deploy / Deploy", "skipped")],
        # A newer release was already live.
        without_step(a_deploy(Test="skipped"), "Deploy"),
        a_deploy(Deploy="failure", Test="skipped"),
        a_deploy(Test="failure", Rollback="success"),
        a_deploy(Test="failure", Rollback="failure"),
        a_deploy(Test="cancelled"),
        # Only the standby.
        a_deploy("publish / deploy-standby"),
    ],
)
def test_a_deploy_that_didnt_go_live_and_stay_isnt_recorded(jobs: list[dict[str, Any]]) -> None:
    for conclusion in ("success", "failure"):
        assert record(Sentry(actions([a_run(conclusion=conclusion)], jobs))) == []


def test_what_is_recorded_already_isnt_added_again() -> None:
    sentry = Sentry(actions([MERGED], JOBS))
    record(sentry)
    assert len(record(sentry)) == 1


def by_hand(id: int, ended: str, **changes: Any) -> dict[str, Any]:
    return a_run(
        id=id,
        path=".github/workflows/cd-publish.yml",
        event="workflow_dispatch",
        display_title="v1.2.0",
        conclusion="success",
        updated_at=f"2027-01-02T{ended}:00Z",
        **changes,
    )


def done(at: str) -> dict[str, Any]:
    jobs = [job | {"completed_at": f"2027-01-02T{at}:00Z"} for job in a_deploy("deploy")]
    return {"jobs": jobs}


def test_a_redeploy_by_hand_of_an_older_tag_is_another_deploy_of_it() -> None:
    # Newest first, as GitHub lists them.
    listed = [by_hand(9, "11:40"), by_hand(8, "11:20")]
    jobs = {"/runs/9/attempts/1/jobs": done("11:39"), "/runs/8/attempts/1/jobs": done("11:19")}
    sentry = Sentry(actions(listed, [], **jobs))
    for _ in range(2):
        found = [(d["version"], d["dateFinished"][11:16]) for d in record(sentry)]
        assert found == [("finances@v1.2.0", "11:19"), ("finances@v1.2.0", "11:39")]


def test_a_deploy_kept_from_an_earlier_attempt_isnt_recorded_again() -> None:
    # Re-running only a later job lists the deploy as it was.
    sentry = Sentry(actions([MERGED], JOBS))
    record(sentry)
    again = a_run(conclusion="success", run_attempt=2, run_started_at="2027-01-02T09:00:00Z")
    sentry.routes |= actions([again], JOBS)
    assert len(record(sentry)) == 1


def test_a_deploy_counts_though_a_later_job_of_its_run_failed() -> None:
    standby = a_deploy("publish / deploy-standby", Test="failure", Rollback="success")
    assert len(record(Sentry(actions([a_run()], [*JOBS, *standby])))) == 1


def test_a_healthy_standby_isnt_a_second_deploy() -> None:
    jobs = [*JOBS, *a_deploy("publish / deploy-standby")]
    assert len(record(Sentry(actions([MERGED], jobs)))) == 1


def test_an_app_without_a_smoke_test_counts_once_deployed() -> None:
    assert len(record(Sentry(actions([MERGED], a_deploy(Test="skipped"))))) == 1


def test_an_app_that_doesnt_report_to_sentry_has_no_releases() -> None:
    more = {
        "/users/jay-withers/repos": [a_repo("observability")],
        "/observability/actions/runs?": {"workflow_runs": [a_run("observability")]},
    }
    assert record(Sentry(actions([], JOBS, **more))) == []


def test_a_deploy_whose_version_cant_be_told_is_said(capsys: pytest.CaptureFixture[str]) -> None:
    sentry = Sentry(actions([MERGED], JOBS, **{"/finances/tags": []}))
    assert record(sentry) == []
    assert sentry.releases == {}
    assert "::warning::A deploy of finances has no release tag" in capsys.readouterr().out


def test_a_repo_that_cant_be_read_fails_the_run_after_the_others() -> None:
    more = {"/health/actions/runs?": refusal(502)}
    repos = [a_repo("health"), a_repo("finances")]
    sentry = Sentry(actions([MERGED], JOBS, **more, **{"/users/jay-withers/repos": repos}))
    assert len(record(sentry, code=1)) == 1


@pytest.mark.parametrize(
    ("status", "tried", "code"),
    # One release it won't take says nothing about the next: health has two, finances one.
    [(400, 3, 0), (404, 3, 0), (413, 3, 0), (403, 1, 1), (429, 1, 1), (500, 1, 1)],
)
def test_only_sentry_taking_nothing_fails_the_run(
    status: int, tried: int, code: int, capsys: pytest.CaptureFixture[str]
) -> None:
    more = {
        "/health/actions/runs?": {"workflow_runs": [a_run("health"), a_run("health", 8)]},
        "/health/tags": [{"name": "v2.0.0", "commit": {"sha": "abc"}}],
    }
    sentry = Sentry(actions([MERGED], JOBS, **more))
    sentry.refuses = refusal(status)
    record(sentry, code=code)
    assert len([url for _, url, _ in sentry.sent if url.startswith(ORG)]) == tried
    said = "".join(capsys.readouterr())
    assert f"::{'error' if code else 'warning'}::HTTP {status} from Sentry" in said
    assert not any(secret in said for secret in (TOKEN, "gh-token"))


def test_no_token_is_a_notice_and_reads_nothing(capsys: pytest.CaptureFixture[str]) -> None:
    api = FakeApi()
    assert main(["releases"], ENV, api) == 0
    assert "::notice::SENTRY_RELEASE_TOKEN is not set" in capsys.readouterr().out
    assert api.sent == []


def test_a_run_github_refuses_doesnt_hide_the_next(capsys: pytest.CaptureFixture[str]) -> None:
    gone = {"/finances/actions/runs/8/attempts/1/jobs": refusal(404)}
    older = a_run(id=8, conclusion="success", updated_at="2027-01-02T11:40:00Z")
    assert len(record(Sentry(actions([MERGED, older], JOBS, **gone)))) == 1
    assert "::warning::HTTP 404" in capsys.readouterr().out
