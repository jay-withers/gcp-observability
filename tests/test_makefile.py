"""The targets that read Terraform's outputs, with a stand-in `terraform`."""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]

# Outputs exist only once the state backend is configured, as with the real one.
TERRAFORM = """#!/bin/sh
case "$*" in
  *" init "*-backend-config=*) touch "$FAKE_STATE/ready" ;;
  *" output -raw base_url"*) [ -z "$FAKE_BASE_URL" ] || exit "$FAKE_BASE_URL"; echo value ;;
  *" output -raw otlp_endpoint"*) [ -z "$FAKE_OTLP" ] || exit "$FAKE_OTLP"; echo otlp ;;
  *" output "*) [ -f "$FAKE_STATE/ready" ] && [ -z "$FAKE_UNAPPLIED" ] || exit 1; echo value ;;
esac
"""


def make(tmp_path: Path, target: str, **env: str) -> subprocess.CompletedProcess[str]:
    fake = tmp_path / "bin" / "terraform"
    fake.parent.mkdir(exist_ok=True)
    fake.write_text(TERRAFORM)
    fake.chmod(0o755)
    inherited = {k: v for k, v in os.environ.items() if not k.startswith("MAKE")}
    return subprocess.run(
        ["make", "-C", str(ROOT), "--no-print-directory", target],
        capture_output=True,
        text=True,
        env={
            **inherited,
            "PATH": f"{fake.parent}:{os.environ['PATH']}",
            "FAKE_STATE": str(tmp_path),
            **env,
        },
    )


@pytest.mark.parametrize(("target", "shown"), [("secrets", "--project value "), ("url", "value")])
def test_reading_an_output_configures_the_backend_first(
    tmp_path: Path, target: str, shown: str
) -> None:
    result = make(tmp_path, target)
    assert result.returncode == 0, result.stderr
    assert shown in result.stdout


def test_secrets_prints_a_command_for_each_secret(tmp_path: Path) -> None:
    result = make(tmp_path, "secrets")
    assert result.returncode == 0, result.stderr
    for name in ("APP-PASSCODE", "MCP-TOKEN", "GOOGLE-SIGN-IN", "OTLP-TOKEN"):
        assert f"gcloud secrets versions add {name} --project value --data-file=-" in result.stdout


@pytest.mark.parametrize("target", ["secrets", "url"])
def test_a_missing_output_fails_the_target(tmp_path: Path, target: str) -> None:
    assert make(tmp_path, target, FAKE_UNAPPLIED="1").returncode != 0


def fake_gcloud(tmp_path: Path) -> None:
    gcloud = tmp_path / "bin" / "gcloud"
    gcloud.parent.mkdir()
    gcloud.write_text('#!/bin/sh\necho "ran gcloud $*"\n')
    gcloud.chmod(0o755)


def test_deploy_sets_what_terraform_leaves_alone(tmp_path: Path) -> None:
    """The service's env is under ignore_changes, so Terraform can't add to it."""
    fake_gcloud(tmp_path)
    result = make(tmp_path, "deploy", IMAGE_TAG="v1.2.3")
    assert result.returncode == 0, result.stderr
    # The last line: make echoes the recipe before the stand-in prints what it was given.
    ran = result.stdout.splitlines()[-1]
    assert ran.endswith(
        "--update-env-vars IMAGE_TAG=v1.2.3,GCP_PROJECT=value,BASE_URL=value,OTLP_ENDPOINT=otlp"
    )


def test_deploy_passes_on_an_empty_otlp_endpoint_which_turns_telemetry_off(tmp_path: Path) -> None:
    fake_gcloud(tmp_path)
    result = make(tmp_path, "deploy", IMAGE_TAG="v1.2.3", FAKE_OTLP="0")
    assert result.returncode == 0, result.stderr
    assert result.stdout.splitlines()[-1].endswith(",OTLP_ENDPOINT=")


def test_deploy_stops_when_terraform_has_no_otlp_endpoint_output_yet(tmp_path: Path) -> None:
    fake_gcloud(tmp_path)
    result = make(tmp_path, "deploy", IMAGE_TAG="v1.2.3", FAKE_OTLP="1")
    assert result.returncode != 0
    assert "cd-terraform" in result.stderr
    assert "ran gcloud" not in result.stdout


@pytest.mark.parametrize("status", ["1", "0"], ids=["missing", "empty"])
def test_deploy_stops_without_a_base_url(tmp_path: Path, status: str) -> None:
    """Deployed empty, it would hide the Google button until the next deploy."""
    fake_gcloud(tmp_path)
    result = make(tmp_path, "deploy", IMAGE_TAG="v1.2.3", FAKE_BASE_URL=status)
    assert result.returncode != 0
    assert "cd-terraform" in result.stderr
    assert "ran gcloud" not in result.stdout
