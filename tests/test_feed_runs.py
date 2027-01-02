"""Which workflow runs the Sentry feed looks at."""

from __future__ import annotations

import re
from datetime import datetime
from pathlib import Path
from typing import Any

import pytest

from observability.feeds import failures, releases, runs
from observability.feeds.github import GitHub
from observability.feeds.http import FeedError

from .fake_actions import a_repo
from .fake_api import FakeApi, answer

ROOT = Path(__file__).resolve().parents[1]


def github(routes: dict[str, Any]) -> GitHub:
    return GitHub(FakeApi(routes), "gh-token")


def test_every_public_repo_is_covered_but_the_parked_archived_and_forked() -> None:
    listed = [
        a_repo("health"),
        a_repo("git-demo", default_branch="trunk"),
        a_repo("old", archived=True),
        a_repo("copied", fork=True),
        a_repo("hidden", visibility="private"),
        a_repo("market-agent"),
        a_repo("terraform-root-aks"),
    ]
    found = runs.repos(github({"/users/jay-withers/repos": listed}))
    assert found == [("health", "main"), ("git-demo", "trunk")]


def own(id: int, started: str, conclusion: str = "success") -> dict[str, Any]:
    return {
        "id": id,
        "status": "completed" if conclusion else "in_progress",
        "conclusion": conclusion or None,
        "run_started_at": f"{started}:00Z",
        "event": "schedule",
        "head_repository": {"full_name": "jay-withers/gcp-observability"},
    }


def at(text: str) -> datetime:
    return datetime.fromisoformat(f"{text}:00+00:00")


def window(
    *before: dict[str, Any], started: str = "2027-01-02T12:07", jobs: dict[str, Any] | None = None
) -> tuple[datetime, datetime]:
    me = own(100, started, "")
    routes = {
        "/actions/runs/100": me,
        "/actions/workflows/schedule-sentry.yml/runs": {"workflow_runs": [me, *before]},
    } | (jobs or {})
    return runs.window(github(routes), "100", "Send failures")


def test_a_run_looks_from_where_the_last_successful_one_stopped() -> None:
    since, until = window(
        own(99, "2027-01-02T11:37", "cancelled"),
        own(98, "2027-01-02T11:07"),
        own(97, "2027-01-02T10:37"),
    )
    assert (since, until) == (at("2027-01-02T11:05"), at("2027-01-02T12:05"))
    # The run before stopped exactly where this one starts.
    assert window(own(97, "2027-01-02T10:37"), started="2027-01-02T11:07")[1] == since


def test_the_first_run_looks_back_two_hours() -> None:
    assert window() == (at("2027-01-02T10:05"), at("2027-01-02T12:05"))


def step_jobs(**conclusions: str) -> dict[str, Any]:
    steps = [{"name": n.replace("_", " "), "conclusion": c} for n, c in conclusions.items()]
    return {"jobs": [{"steps": steps}]}


def test_a_failed_run_counts_for_the_half_of_it_that_worked() -> None:
    before = [
        own(99, "2027-01-02T11:37", "failure"),
        own(98, "2027-01-02T11:07", "failure"),
        own(97, "2027-01-02T10:37"),
    ]
    jobs = {
        "/actions/runs/99/jobs": step_jobs(Send_failures="failure", Record_releases="success"),
        "/actions/runs/98/jobs": step_jobs(Send_failures="success", Record_releases="failure"),
    }
    assert window(*before, jobs=jobs)[0] == at("2027-01-02T11:05")


def test_runs_that_have_never_worked_are_all_caught_up() -> None:
    before = [own(99, "2027-01-02T11:37", "failure"), own(98, "2027-01-02T11:07", "failure")]
    jobs = {"/jobs": step_jobs(Send_failures="failure")}
    assert window(*before, jobs=jobs)[0] == at("2027-01-02T09:05")


def test_a_long_gap_is_cut_to_what_is_listed(capsys: pytest.CaptureFixture[str]) -> None:
    assert window(own(99, "2026-12-20T11:37"))[0] == at("2026-12-31T12:05")
    assert "::warning::" in capsys.readouterr().out


SINCE, UNTIL = at("2027-01-02T11:05"), at("2027-01-02T12:05")


def run(id: int = 7, **changes: Any) -> dict[str, Any]:
    """As GitHub lists a run, where a `run-name` replaces the workflow's own name."""
    return {
        "id": id,
        "name": "v1.2.3",
        "display_title": "v1.2.3",
        "path": ".github/workflows/cd-publish.yml",
        "event": "workflow_dispatch",
        "status": "completed",
        "conclusion": "failure",
        "run_attempt": 1,
        "head_branch": "main",
        "head_sha": "abc",
        "head_repository": {"full_name": "jay-withers/health"},
        "html_url": f"https://github.com/jay-withers/health/actions/runs/{id}",
        "run_started_at": "2027-01-02T11:30:00Z",
        "updated_at": "2027-01-02T11:40:00Z",
    } | changes


def ended(*listed: dict[str, Any], **routes: Any) -> list[runs.Run]:
    found = {"/health/actions/runs?": {"total_count": len(listed), "workflow_runs": listed}}
    return runs.ended(github(found | routes), "health", "main", SINCE, UNTIL)


def test_a_run_is_named_after_its_file_as_a_run_name_hides_the_workflows() -> None:
    [found] = ended(run())
    assert (found.repo, found.id, found.attempt) == ("health", 7, 1)
    assert (found.workflow, found.title) == ("cd-publish", "v1.2.3")
    assert found.url == "https://github.com/jay-withers/health/actions/runs/7/attempts/1"
    assert found.ended == at("2027-01-02T11:40")


@pytest.mark.parametrize(
    "changes",
    [
        {"event": "pull_request"},
        {"event": "pull_request_target"},
        {"event": "merge_group"},
        {"path": "dynamic/dependabot/dependabot-updates"},
        {"head_repository": {"full_name": "stranger/health"}},
        {"head_repository": None},
        {"head_branch": "feat/x"},
        {"status": "in_progress", "conclusion": None},
        # The ends of the window: the first was the last run's, the second is the next one's.
        {"updated_at": "2027-01-02T11:05:00Z"},
        {"updated_at": "2027-01-02T12:05:01Z"},
    ],
)
def test_only_the_repos_own_runs_on_its_default_branch_that_ended_since_count(
    changes: dict[str, Any],
) -> None:
    assert ended(run(**changes)) == []


def test_an_attempt_that_was_rerun_before_it_was_seen_still_counts() -> None:
    latest = run(
        run_attempt=3,
        status="in_progress",
        conclusion=None,
        run_started_at="2027-01-02T11:50:00Z",
        updated_at="2027-01-02T11:55:00Z",
    )
    second = run(run_attempt=2, run_started_at="2027-01-02T11:20:00Z")
    first = run(run_attempt=1, updated_at="2027-01-02T11:01:00Z")
    found = ended(
        latest, **{"/actions/runs/7/attempts/2": second, "/actions/runs/7/attempts/1": first}
    )
    assert [r.attempt for r in found] == [2]


def test_attempts_from_before_the_window_are_not_looked_up() -> None:
    latest = run(run_attempt=2, run_started_at="2027-01-02T11:00:00Z")
    assert [r.attempt for r in ended(latest)] == [2]


def test_more_runs_than_github_lists_is_an_error() -> None:
    with pytest.raises(FeedError):
        ended(*[run()] * 1000)


def a_run(**changes: Any) -> runs.Run:
    [found] = ended(run(**changes))
    return found


TAGS = {
    "/health/tags": [
        {"name": "v1.3.0", "commit": {"sha": "abc"}},
        {"name": "v1", "commit": {"sha": "abc"}},
        {"name": "v1.2.9", "commit": {"sha": "def"}},
    ]
}


def test_a_publish_by_hand_is_for_the_tag_in_its_title() -> None:
    assert runs.version(github({}), a_run(display_title="v1.2.3")) == "v1.2.3"
    assert runs.version(github({}), a_run(display_title="cd-publish")) == ""


def test_a_merge_is_for_the_release_tagged_on_its_commit() -> None:
    merge = {"path": ".github/workflows/cd-tag.yml", "event": "push", "display_title": "v9.9.9"}
    assert runs.version(github(TAGS), a_run(**merge)) == "v1.3.0"
    assert runs.version(github(TAGS), a_run(**merge, head_sha="other")) == ""


@pytest.mark.parametrize(
    ("command", "step", "secret"),
    [
        ("failures", failures.STEP, "SENTRY_GITHUB_DSN"),
        ("releases", releases.STEP, "SENTRY_RELEASE_TOKEN"),
    ],
)
def test_the_workflow_has_the_steps_that_the_window_looks_for(
    command: str, step: str, secret: str
) -> None:
    text = (ROOT / ".github" / "workflows" / runs.WORKFLOW).read_text()
    steps = {part.partition("\n")[0]: part for part in text.split("- name: ")[1:]}
    assert f"run: python3 -m observability.feeds {command}\n" in steps[step]
    assert [name for name, part in steps.items() if f"secrets.{secret} " in part] == [step]


def test_a_step_that_hangs_leaves_time_for_the_other() -> None:
    # Out of time as a job, GitHub cancels both.
    text = (ROOT / ".github" / "workflows" / runs.WORKFLOW).read_text()
    [job] = re.findall(r"^    timeout-minutes: (\d+)$", text, re.MULTILINE)
    steps = re.findall(r"^        timeout-minutes: (\d+)$", text, re.MULTILINE)
    assert len(steps) == 2
    assert sum(map(int, steps)) < int(job)


def test_the_feeds_own_runs_are_left_out() -> None:
    def found(repo: str) -> list[runs.Run]:
        own = run(
            path=".github/workflows/schedule-sentry.yml",
            head_repository={"full_name": f"jay-withers/{repo}"},
        )
        routes = {"/actions/runs?": {"workflow_runs": [own]}}
        return runs.ended(github(routes), repo, "main", SINCE, UNTIL)

    assert found("gcp-observability") == []
    assert len(found("health")) == 1


@pytest.mark.parametrize(
    "changes",
    [
        {"event": "pull_request"},
        {"event": "push"},
        {"head_repository": {"full_name": "stranger/gcp-observability"}},
        {"head_repository": None},
    ],
)
def test_only_the_feeds_own_scheduled_or_dispatched_runs_move_its_window(
    changes: dict[str, Any],
) -> None:
    before = [own(99, "2027-01-02T11:37") | changes, own(98, "2027-01-02T11:07")]
    assert window(*before)[0] == at("2027-01-02T11:05")


def test_a_rerun_of_a_run_up_to_a_week_old_is_looked_for() -> None:
    api = FakeApi({"/actions/runs?": {"workflow_runs": []}})
    runs.ended(GitHub(api, "gh-token"), "health", "main", SINCE, UNTIL)
    [(_, url, _)] = api.sent
    assert "created=%3E%3D2026-12-26T12%3A05%3A00Z" in url


def test_an_earlier_attempt_github_refuses_doesnt_hide_the_rest(
    capsys: pytest.CaptureFixture[str],
) -> None:
    gone = {"/actions/runs/7/attempts/1": answer({}, 404)}
    found = ended(run(run_attempt=2), run(8), **gone)
    assert [(r.id, r.attempt) for r in found] == [(7, 2), (8, 1)]
    assert "::warning::HTTP 404" in capsys.readouterr().out
