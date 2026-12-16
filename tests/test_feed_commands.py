"""`python -m observability.feeds`, as the scheduled workflows run it."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

from observability.feeds.__main__ import main

from .fake_api import FakeApi, answer

ROOT = Path(__file__).resolve().parents[1]
RUN = "https://github.com/jay-withers/gcp-observability/actions/runs/9/attempts/1"
BASE = {"GCP_EVENTS_PROJECT": "events-project", "RUN_URL": RUN, "GOOGLE_ACCESS_TOKEN": "g-token"}


def outputs(path: Path) -> dict[str, str]:
    return dict(line.split("=", 1) for line in path.read_text().splitlines())


def test_the_feeds_need_nothing_installed() -> None:
    # The workflows run them on the runner's Python, beside a GitHub App token.
    code = "import sys; sys.path.insert(0, 'src'); import observability.feeds.__main__"
    subprocess.run([sys.executable, "-I", "-S", "-c", code], cwd=ROOT, check=True)


def test_an_unconfigured_github_app_is_a_notice_not_a_failure(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    out = tmp_path / "out"
    env = {
        "GCP_EVENTS_PROJECT": "p",
        "GCP_WORKLOAD_IDENTITY_PROVIDER": "w",
        "GCP_SERVICE_ACCOUNT": "s",
        "NEEDS_APP": "true",
        "GITHUB_OUTPUT": str(out),
    }
    assert main(["configured"], env, FakeApi()) == 0
    assert (outputs(out)["events"], outputs(out)["app"]) == ("true", "false")
    assert "::notice::" in capsys.readouterr().out

    out.unlink()
    env |= {"APP_ID": "1", "APP_KEY": "-----BEGIN KEY-----"}
    assert main(["configured"], env, FakeApi()) == 0
    assert outputs(out)["app"] == "true"
    assert outputs(out)["repos"] == "finances,health,gcp-observability,gcp-landingzone"


def test_no_events_project_is_a_notice_not_a_failure(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    out = tmp_path / "out"
    assert main(["configured"], {"GITHUB_OUTPUT": str(out)}, FakeApi()) == 0
    assert outputs(out)["events"] == "false"
    assert "::notice::GCP_EVENTS_PROJECT" in capsys.readouterr().out


@pytest.mark.parametrize(
    ("job", "result", "note", "status"),
    [
        ("success", "success", "", "ok"),
        ("success", "success", "no data", "no data"),
        ("success", "skipped", "", "skipped"),
        ("failure", "failure", "", "failed"),
        # The token step failed, so the read never ran.
        ("failure", "skipped", "", "failed"),
    ],
)
def test_the_outcome_of_a_run_is_recorded(job: str, result: str, note: str, status: str) -> None:
    api = FakeApi({"entries:write": {}})
    env = BASE | {"JOB_STATUS": job, "READ_OUTCOME": result, "READ_NOTE": note}
    assert main(["outcome", "cost-feed"], env, api) == 0
    [row] = api.written("ops-events")
    assert (row["Kind"], row["Status"], row["RunUrl"]) == ("cost-feed", status, RUN)


def test_a_failing_feed_says_where_and_never_what(
    capsys: pytest.CaptureFixture[str],
) -> None:
    api = FakeApi({"/repos/": answer({"message": "CVE-2026-1 in secret-package"}, 500)})
    assert main(["vulnerabilities"], BASE | {"GH_TOKEN": "gh-token"}, api) == 1
    said = "".join(capsys.readouterr())
    assert "500" in said
    for secret in ("CVE-2026-1", "secret-package", "gh-token", "g-token"):
        assert secret not in said
    assert not api.written("vulnerabilities")


def test_a_surprising_answer_is_not_echoed(capsys: pytest.CaptureFixture[str]) -> None:
    api = FakeApi({"/repos/": ["CVE-2026-1"]})
    assert main(["vulnerabilities"], BASE | {"GH_TOKEN": "gh-token"}, api) == 1
    assert "CVE-2026-1" not in "".join(capsys.readouterr())
