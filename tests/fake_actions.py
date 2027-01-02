"""GitHub's workflow runs and jobs, in the shapes its API gives."""

from __future__ import annotations

from typing import Any

from observability.feeds.http import Response

from .fake_api import answer

KEY, TOKEN = "fakepublickey", "fake-release-token"
DSN = f"https://{KEY}@o1.ingest.example/42"
ENV = {"GH_TOKEN": "gh-token", "GITHUB_RUN_ID": "100", "SENTRY_GITHUB_DSN": DSN}
NOW = "2027-01-02T12:07:00Z"


def a_repo(name: str, **changes: Any) -> dict[str, Any]:
    return {
        "name": name,
        "default_branch": "main",
        "archived": False,
        "fork": False,
        "visibility": "public",
    } | changes


def a_run(repo: str = "finances", id: int = 7, **changes: Any) -> dict[str, Any]:
    """A merge's cd-tag run, which failed ten minutes before the feed ran."""
    return {
        "id": id,
        "name": "cd-tag",
        "display_title": "feat: a thing (#12)",
        "path": ".github/workflows/cd-tag.yml",
        "event": "push",
        "status": "completed",
        "conclusion": "failure",
        "run_attempt": 1,
        "head_branch": "main",
        "head_sha": "abc",
        "head_repository": {"full_name": f"jay-withers/{repo}"},
        "html_url": f"https://github.com/jay-withers/{repo}/actions/runs/{id}",
        "run_started_at": "2027-01-02T11:30:00Z",
        "updated_at": "2027-01-02T11:57:00Z",
    } | changes


def a_step(name: str, conclusion: str = "success") -> dict[str, Any]:
    return {
        "name": name,
        "conclusion": conclusion,
        "started_at": "2027-01-02T11:50:00Z",
        "completed_at": "2027-01-02T11:50:30Z",
    }


def a_job(
    name: str, conclusion: str = "success", step: str = "Run", id: int = 0, **changes: Any
) -> dict[str, Any]:
    return {
        "id": id or 1000 + sum(map(ord, name)),
        "name": name,
        "conclusion": conclusion,
        "run_attempt": 1,
        "started_at": "2027-01-02T11:49:00Z",
        "completed_at": "2027-01-02T11:51:00Z",
        "html_url": "https://github.com/jay-withers/finances/actions/runs/7/job/1",
        "steps": []
        if conclusion == "skipped"
        else [a_step("Set up job"), a_step(step, conclusion), a_step("Complete job")],
    } | changes


def a_deploy(under: str = "publish / deploy", **conclusions: str) -> list[dict[str, Any]]:
    """The jobs of one deploy, where a stage not named went well. Rollback is skipped."""
    stages = {"Deploy": "success", "Test": "success", "Rollback": "skipped", "Report": "success"}
    steps = {"Deploy": "Deploy", "Test": "Smoke test", "Rollback": "Roll back"}
    return [
        a_job(f"{under} / Gate (dev)", step="Hold or deploy"),
        *(
            a_job(f"{under} / Deploy / {stage}", conclusion, steps.get(stage, "Report"))
            for stage, conclusion in (stages | conclusions).items()
        ),
    ]


def actions(
    runs: list[dict[str, Any]], jobs: list[dict[str, Any]], **routes: Any
) -> dict[str, Any]:
    """Routes where `runs` are finances' and each has `jobs`. No other repo has any."""
    mine = {"id": 100, "status": "in_progress", "conclusion": None, "run_started_at": NOW}
    return {
        "/users/jay-withers/repos": [a_repo("finances"), a_repo("health")],
        "/gcp-observability/actions/runs/100": mine,
        "/actions/workflows/schedule-sentry.yml/runs": {"workflow_runs": [mine]},
        "/health/actions/runs?": {"total_count": 0, "workflow_runs": []},
        "/finances/actions/runs?": {"total_count": len(runs), "workflow_runs": runs},
        "/jobs?": {"total_count": len(jobs), "jobs": jobs},
        "/logs": answer(b"2027-01-02T11:50:10.1234567Z it broke"),
        "/finances/tags": [{"name": "v1.3.0", "commit": {"sha": "abc"}}],
    } | routes


def refusal(status: int) -> Response:
    return answer({"detail": f"{KEY} {TOKEN}"}, status)
