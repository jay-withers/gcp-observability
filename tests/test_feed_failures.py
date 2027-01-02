"""Failed workflow runs, as they reach Sentry."""

from __future__ import annotations

import json
import re
from typing import Any

import pytest

from observability.feeds.__main__ import main
from observability.feeds.http import FeedError

from .fake_actions import ENV, KEY, a_deploy, a_job, a_run, actions, refusal
from .fake_api import FakeApi, answer

TAGGED = a_job("tag / Tag")


def events(api: FakeApi) -> list[dict[str, Any]]:
    """The one event in each envelope, in the order sent."""
    found = []
    for _, url, body in api.sent:
        if url == "https://o1.ingest.example/api/42/envelope/":
            top, header, payload = body.splitlines()
            assert json.loads(header) == {"type": "event", "length": len(payload)}
            found.append(json.loads(payload))
            assert json.loads(top) == {"event_id": found[-1]["event_id"]}
    return found


def sent(
    runs: list[dict[str, Any]],
    jobs: list[dict[str, Any]],
    routes: dict[str, Any] | None = None,
    code: int = 0,
) -> list[dict[str, Any]]:
    api = FakeApi({"/envelope/": {}} | actions(runs, jobs) | (routes or {}))
    assert main(["failures"], ENV, api) == code
    return events(api)


def test_each_failed_job_is_one_event() -> None:
    jobs = [TAGGED, a_job("scan", "failure", id=1), a_job("lint", "timed_out", id=2)]
    first, second = sent([a_run()], jobs)
    assert first["logentry"] == {"formatted": "finances: cd-tag failed at scan"}
    assert second["logentry"] == {"formatted": "finances: cd-tag timed out at lint"}
    assert first["level"] == "error"
    assert first["timestamp"] == "2027-01-02T11:51:00Z"


@pytest.mark.parametrize("conclusion", ["success", "cancelled", "skipped", "action_required"])
def test_a_run_that_didnt_fail_sends_nothing(conclusion: str) -> None:
    # A job allowed to fail leaves its run green.
    assert sent([a_run(conclusion=conclusion)], [a_job("optional", "failure")]) == []


def test_a_run_with_no_failed_job_is_one_event() -> None:
    [never_started] = sent([a_run()], [])
    assert never_started["logentry"] == {"formatted": "finances: cd-tag failed to start"}
    assert never_started["timestamp"] == "2027-01-02T11:57:00Z"
    [no_job] = sent([a_run(conclusion="timed_out")], [TAGGED])
    assert no_job["logentry"] == {"formatted": "finances: cd-tag timed out"}


def test_a_failure_kept_from_an_earlier_attempt_isnt_sent_again() -> None:
    # Re-running one job lists the others as they were.
    kept = a_job("scan", "failure", id=1)
    rerun = a_job("lint", "failure", id=2, run_attempt=2)
    again = a_run(run_attempt=2, run_started_at="2027-01-02T09:00:00Z")
    [only] = sent([again], [kept, rerun])
    assert only["logentry"] == {"formatted": "finances: cd-tag failed at lint"}
    assert sent([again], [kept]) == []


@pytest.mark.parametrize(
    ("job", "said"),
    [
        ("apply", "apply"),
        ("apply / Apply (dev)", "apply / Apply (dev)"),
        ("publish / publish / Build finances", "publish / Build finances"),
        ("publish / deploy / Deploy / Test", "Deploy / Test"),
        ("deploy / Deploy / Test", "Deploy / Test"),
        ("publish / deploy-standby / Deploy / Test", "deploy-standby / Deploy / Test"),
        ("publish / deploy-standby / Gate (dev)", "deploy-standby / Gate (dev)"),
    ],
)
def test_the_title_says_where_without_the_whole_path(job: str, said: str) -> None:
    [event] = sent([a_run()], [a_job(job, "failure")])
    assert event["logentry"]["formatted"] == f"finances: cd-tag failed at {said}"


def test_an_event_says_what_failed_and_links_to_it() -> None:
    [event] = sent([a_run()], [a_job("scan / Scan", "failure", step="Run the scan", id=5)])
    assert event["tags"] == {
        "repo": "finances",
        "workflow": "cd-tag",
        "job": "scan / Scan",
        "step": "Run the scan",
        "event": "push",
        "attempt": "1",
        "branch": "main",
    }
    assert event["contexts"]["run"] == {
        "url": "https://github.com/jay-withers/finances/actions/runs/7/attempts/1",
        "job_url": "https://github.com/jay-withers/finances/actions/runs/7/job/1",
        "conclusion": "failure",
        "title": "feat: a thing (#12)",
    }


def test_an_event_for_a_whole_run_names_no_job() -> None:
    [event] = sent([a_run()], [])
    assert not {"job", "step"} & set(event["tags"])
    assert "job_url" not in event["contexts"]["run"]


def test_a_repeat_joins_its_issue_and_the_same_failure_keeps_its_id() -> None:
    job = a_job("scan", "failure", id=5)
    [first], [same], [other] = (
        sent([a_run()], [job]),
        sent([a_run()], [job]),
        sent([a_run(id=8)], [job | {"id": 6}]),
    )
    assert re.fullmatch("[0-9a-f]{32}", first["event_id"])
    assert first["event_id"] == same["event_id"] != other["event_id"]
    assert first["fingerprint"] == other["fingerprint"] == ["finances", "cd-tag", "scan"]


def test_an_event_has_the_end_of_the_failed_steps_log() -> None:
    log = (
        b"2027-01-02T11:49:10.1234567Z setting up\n"
        b"2027-01-02T11:50:10.1234567Z ##[error]it broke \xff\n"
        b"2027-01-02T11:50:50.1234567Z tidying up\n"
    )
    job = a_job("scan", "failure", id=5)
    [event] = sent([a_run()], [job], {"/finances/actions/jobs/5/logs": answer(log)})
    assert event["contexts"]["log"] == {"lines": ["Error: it broke \ufffd"]}


@pytest.mark.parametrize("status", [403, 404, 410, 500])
def test_a_log_github_wont_give_is_said_and_stops_nothing(
    status: int, capsys: pytest.CaptureFixture[str]
) -> None:
    jobs = [a_job("scan", "failure", id=5), a_job("lint", "failure", id=6)]
    first, second = sent([a_run()], jobs, {"/jobs/5/logs": refusal(status)})
    assert first["contexts"]["log"] == {"lines": [f"GitHub didn't give the log: HTTP {status}."]}
    assert second["contexts"]["log"] == {"lines": ["it broke"]}
    assert "::warning::GitHub gave no log for 1 failed job(s)." in capsys.readouterr().out


def test_a_run_that_never_started_has_no_log() -> None:
    [event] = sent([a_run()], [])
    assert "log" not in event["contexts"]


def deployment(event: dict[str, Any]) -> tuple[str | None, str | None]:
    return event["tags"].get("deployment"), event["tags"].get("version")


@pytest.mark.parametrize("stage", ["Deploy", "Test"])
@pytest.mark.parametrize("under", ["publish / deploy", "publish / deploy-standby"])
def test_a_failed_deploy_is_marked_with_its_version(under: str, stage: str) -> None:
    jobs = [TAGGED, *a_deploy(under, **{stage: "failure"}, Rollback="success")]
    [event] = sent([a_run()], jobs)
    assert deployment(event) == ("true", "v1.3.0")


def test_a_failed_deploy_by_hand_has_the_version_it_was_given() -> None:
    by_hand = a_run(path=".github/workflows/cd-publish.yml", display_title="v1.2.3")
    [event] = sent([by_hand], a_deploy("deploy", Deploy="failure"))
    assert deployment(event) == ("true", "v1.2.3")


def test_a_release_that_failed_to_build_is_a_failed_deploy() -> None:
    build = a_job("publish / publish / Build finances", "failure")
    never = a_job("publish / deploy", "skipped")
    assert [deployment(e) for e in sent([a_run()], [TAGGED, build, never])] == [("true", "v1.3.0")]


def test_other_failures_are_not_deploys() -> None:
    tag = a_job("tag / Tag", "failure")
    assert [deployment(e) for e in sent([a_run()], [tag, a_job("publish", "skipped")])] == [
        (None, None)
    ]
    # An image that is published for other repos to use.
    image = a_job("publish / publish / Build python-app", "failure")
    assert [deployment(e) for e in sent([a_run()], [TAGGED, image])] == [(None, None)]
    elsewhere = a_run(path=".github/workflows/schedule-drift.yml")
    assert [deployment(e) for e in sent([elsewhere], [a_job("deploy / Deploy", "failure")])] == [
        (None, None)
    ]


def test_a_version_that_cant_be_read_doesnt_hold_the_event_back() -> None:
    [event] = sent([a_run()], a_deploy(Deploy="failure"), {"/finances/tags": refusal(502)})
    assert deployment(event) == ("true", None)


def test_at_most_thirty_are_sent_newest_last(capsys: pytest.CaptureFixture[str]) -> None:
    jobs = [
        a_job("scan", "failure", id=n, completed_at=f"2027-01-02T11:{n:02}:00Z")
        for n in reversed(range(1, 33))
    ]
    times = [event["timestamp"][14:16] for event in sent([a_run()], jobs)]
    assert times == [f"{n:02}" for n in range(3, 33)]
    assert "::notice::2 older failure(s) were left out" in capsys.readouterr().out


@pytest.mark.parametrize("path", ["/health/actions/runs?", "/jobs?"])
def test_a_repo_that_cant_be_read_fails_the_run_after_the_others(
    path: str, capsys: pytest.CaptureFixture[str]
) -> None:
    broken = {"/health/actions/runs?": {"workflow_runs": [a_run("health")]}}
    routes: dict[str, Any] = (
        broken | {path: refusal(503)} | {"/finances/actions/runs/7/": {"jobs": []}}
    )
    [event] = sent([a_run()], [], routes, code=1)
    assert event["tags"]["repo"] == "finances"
    assert "::error::HTTP 503 from https://api.github.com/repos/jay-withers/health/" in (
        capsys.readouterr().out
    )


TWO = [a_job("scan", "failure", id=5), a_job("lint", "failure", id=6)]


@pytest.mark.parametrize("status", [401, 403, 404, 503])
def test_sentry_taking_nothing_fails_the_run_and_names_no_secret(
    status: int, capsys: pytest.CaptureFixture[str]
) -> None:
    assert len(sent([a_run()], TWO, {"/envelope/": refusal(status)}, code=1)) == 1
    said = "".join(capsys.readouterr())
    assert f"::error::HTTP {status} from Sentry" in said
    assert not any(secret in said for secret in (KEY, "ingest.example", "gh-token"))


@pytest.mark.parametrize("status", [400, 413])
def test_an_event_sentry_wont_take_is_skipped_as_it_never_will(
    status: int, capsys: pytest.CaptureFixture[str]
) -> None:
    assert len(sent([a_run()], TWO, {"/envelope/": refusal(status)})) == 2
    assert capsys.readouterr().out.count(f"::warning::HTTP {status} from Sentry") == 2


def test_an_allowance_that_has_run_out_isnt_waited_for(
    capsys: pytest.CaptureFixture[str],
) -> None:
    spent = answer({}, 429, **{"Retry-After": "86400"})
    assert len(sent([a_run()], TWO, {"/envelope/": spent})) == 1
    assert "::warning::Sentry's limit is reached, so 2 failure(s) weren't sent." in (
        capsys.readouterr().out
    )


@pytest.mark.parametrize("headers", [{}, {"retry-after": "60"}, {"Retry-After": "3600"}])
def test_a_short_limit_is_left_for_the_next_run(headers: dict[str, str]) -> None:
    brief = answer({}, 429, **headers)
    assert len(sent([a_run()], TWO, {"/envelope/": brief}, code=1)) == 1


def limited(status: int, **headers: str) -> Any:
    return answer({"message": "no"}, status, **headers)


@pytest.mark.parametrize(
    ("response", "code"),
    [
        (limited(403), 0),
        (limited(404), 0),
        (limited(401), 1),
        (limited(429), 1),
        (limited(403, **{"X-RateLimit-Remaining": "0"}), 1),
        (limited(403, **{"retry-after": "60"}), 1),
        (answer({"message": "You have exceeded a secondary rate limit."}, 403), 1),
    ],
)
def test_only_a_repo_that_may_be_readable_later_fails_the_run(
    response: Any, code: int, capsys: pytest.CaptureFixture[str]
) -> None:
    job = a_job("scan", "failure")
    [event] = sent([a_run()], [job], {"/health/actions/runs?": response}, code=code)
    assert event["tags"]["repo"] == "finances"
    said = f"::{'error' if code else 'warning'}::HTTP {response.status} from https://api.github.com"
    assert said in capsys.readouterr().out


def test_sentry_being_down_fails_the_run_and_names_no_secret(
    capsys: pytest.CaptureFixture[str],
) -> None:
    def down(*_: Any) -> Any:
        raise FeedError("URLError from https://o1.ingest.example/api/42/envelope/")

    assert len(sent([a_run()], TWO, {"/envelope/": down}, code=1)) == 1
    said = "".join(capsys.readouterr())
    assert "::error::no answer from Sentry" in said
    assert "ingest.example" not in said


@pytest.mark.parametrize("dsn", ["nonsense", "https://o1.ingest.example/42", "https://[k@x/42"])
def test_a_malformed_dsn_fails_the_run_without_being_repeated(
    dsn: str, capsys: pytest.CaptureFixture[str]
) -> None:
    api = FakeApi(actions([], []))
    assert main(["failures"], ENV | {"SENTRY_GITHUB_DSN": dsn}, api) == 1
    said = "".join(capsys.readouterr())
    assert "::error::SENTRY_GITHUB_DSN isn't a Sentry DSN" in said
    assert dsn not in said
    assert api.sent == []


def test_no_dsn_is_a_notice_and_reads_nothing(capsys: pytest.CaptureFixture[str]) -> None:
    api = FakeApi()
    assert main(["failures"], ENV | {"SENTRY_GITHUB_DSN": ""}, api) == 0
    assert "::notice::SENTRY_GITHUB_DSN is not set" in capsys.readouterr().out
    assert api.sent == []


TIMEOUT = "The job has exceeded the maximum execution time of 15m0s"


def cancelled(routes: dict[str, Any], code: int = 0) -> list[dict[str, Any]]:
    jobs = [TAGGED, a_job("scan", "cancelled", step="Scan it", id=5)]
    return sent([a_run(conclusion="cancelled")], jobs, routes, code)


def test_a_job_github_cancelled_for_taking_too_long_is_a_failure() -> None:
    notes = [{"message": "The operation was canceled."}, {"message": TIMEOUT}]
    [event] = cancelled({"/finances/check-runs/5/annotations": notes})
    assert event["logentry"] == {"formatted": "finances: cd-tag timed out at scan"}
    assert event["tags"]["step"] == "Scan it"
    assert event["contexts"]["run"]["conclusion"] == "timed_out"


@pytest.mark.parametrize(
    "message",
    [
        "The run was canceled by @someone.",
        "The operation was canceled.",
        "Canceling since a higher priority waiting request for cd-tag exists",
    ],
)
def test_a_job_cancelled_for_another_reason_sends_nothing(message: str) -> None:
    assert cancelled({"/check-runs/": [{"message": message}]}) == []


def test_not_being_told_why_a_job_was_cancelled_is_one_warning(
    capsys: pytest.CaptureFixture[str],
) -> None:
    jobs = [a_job("scan", "cancelled", id=5), a_job("lint", "cancelled", id=6)]
    assert sent([a_run(conclusion="cancelled")], jobs, {"/check-runs/": refusal(403)}) == []
    said = capsys.readouterr().out
    assert said.count("::warning::GitHub won't say why") == 1
    # A passing trouble is looked at again.
    assert cancelled({"/check-runs/": refusal(502)}, code=1) == []


def test_only_the_last_of_a_log_is_read() -> None:
    asked: list[int] = []

    class Api(FakeApi):
        def __call__(self, method: str, url: str, **options: Any) -> Any:
            if url.endswith("/logs"):
                asked.append(options.get("last", 0))
            return super().__call__(method, url, **options)

    api = Api({"/envelope/": {}} | actions([a_run()], [a_job("scan", "failure")]))
    assert main(["failures"], ENV, api) == 0
    assert asked == [1_000_000]


def test_a_run_github_refuses_doesnt_hide_the_next(capsys: pytest.CaptureFixture[str]) -> None:
    gone = {"/finances/actions/runs/8/attempts/1/jobs": refusal(404)}
    [event] = sent([a_run(id=8), a_run()], [a_job("scan", "failure")], gone)
    assert event["contexts"]["run"]["url"].endswith("/runs/7/attempts/1")
    assert "::warning::HTTP 404" in capsys.readouterr().out


def test_a_timeout_beside_a_failure_is_sent_too() -> None:
    jobs = [a_job("scan", "cancelled", id=5), a_job("lint", "failure", id=6)]
    notes = {"/check-runs/5/annotations": [{"message": TIMEOUT}]}
    said = {event["logentry"]["formatted"] for event in sent([a_run()], jobs, notes)}
    assert said == {"finances: cd-tag timed out at scan", "finances: cd-tag failed at lint"}
