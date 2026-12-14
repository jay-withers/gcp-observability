"""The security feed: GitHub's alerts and checkov skips, written to `vulnerabilities`."""

from __future__ import annotations

import io
import tarfile
from typing import Any

from observability.feeds import vulnerabilities
from observability.feeds.github import GitHub
from observability.feeds.skips import skips

from .fake_api import FakeApi, answer


def tarball(files: dict[str, str], link: str = "") -> bytes:
    out = io.BytesIO()
    with tarfile.open(fileobj=out, mode="w:gz") as archive:
        for path, text in files.items():
            info = tarfile.TarInfo(f"jay-withers-repo-abc1234/{path}")
            info.size = len(text.encode())
            archive.addfile(info, io.BytesIO(text.encode()))
        if link:
            info = tarfile.TarInfo(f"jay-withers-repo-abc1234/{link}")
            info.type, info.linkname = tarfile.SYMTYPE, "/etc/passwd"
            archive.addfile(info)
    return out.getvalue()


CODE_ALERT: dict[str, Any] = {
    "tool": {"name": "Trivy"},
    "rule": {"id": "CVE-2026-1", "security_severity_level": "critical", "description": "bad"},
    "most_recent_instance": {
        "message": {"text": "Package: libfoo\nFixed Version: \n"},
        "location": {"path": "Dockerfile", "start_line": 1},
    },
    "html_url": "https://github.com/jay-withers/health/security/code-scanning/1",
    "created_at": "2026-01-01T00:00:00Z",
}
DEPENDABOT_ALERT: dict[str, Any] = {
    "security_advisory": {"severity": "moderate", "ghsa_id": "GHSA-x", "summary": "worse"},
    "security_vulnerability": {"first_patched_version": {"identifier": "2"}},
    "dependency": {"package": {"name": "requests"}, "manifest_path": "uv.lock"},
    "html_url": "https://github.com/jay-withers/health/security/dependabot/1",
    "created_at": "2026-01-02T00:00:00Z",
}


def github(routes: dict[str, Any]) -> GitHub:
    return GitHub(FakeApi(routes), "gh-token")


def test_alerts_and_skips_become_rows() -> None:
    terraform = (
        'resource "x" "y" {\n'
        "  # checkov:skip=CKV_GCP_1: public on purpose,\n"
        "  # behind a passcode.\n}\n"
    )
    gh = github(
        {
            "/repos/jay-withers/health/code-scanning/alerts": [CODE_ALERT],
            "/repos/jay-withers/health/dependabot/alerts": [DEPENDABOT_ALERT],
            "/repos/jay-withers/health/tarball": answer(tarball({"terraform/main.tf": terraform})),
        }
    )
    trivy, dependabot, waiver = vulnerabilities.read(gh, ["health"])
    assert (trivy["Tool"], trivy["Severity"], trivy["CveId"], trivy["Package"]) == (
        "trivy",
        "critical",
        "CVE-2026-1",
        "libfoo",
    )
    assert (trivy["Fixable"], trivy["Location"], trivy["State"]) == (False, "Dockerfile:1", "open")
    assert (dependabot["Severity"], dependabot["Fixable"]) == ("medium", True)
    assert (waiver["State"], waiver["RuleId"], waiver["Location"]) == (
        "accepted",
        "CKV_GCP_1",
        "terraform/main.tf:2",
    )
    assert waiver["Summary"] == "public on purpose, behind a passcode."
    assert waiver["AlertUrl"].endswith("/health/blob/abc1234/terraform/main.tf#L2")


def test_every_page_of_alerts_is_read() -> None:
    next_page = '<https://api.github.com/next-page>; rel="next"'
    gh = github(
        {
            "code-scanning/alerts": answer([CODE_ALERT], Link=next_page),
            "next-page": [CODE_ALERT],
            "dependabot/alerts": [],
            "tarball": answer(tarball({})),
        }
    )
    assert len(vulnerabilities.read(gh, ["health"])) == 2


def test_a_clean_repo_and_an_unscanned_one_read_differently() -> None:
    off = answer({"message": "Code Security must be enabled; no analysis found"}, 404)
    disabled = answer({"message": "Dependabot alerts are disabled for this repository."}, 403)
    gh = github(
        {
            "/health/code-scanning": [],
            "/health/dependabot": [],
            "/gcp-landingzone/code-scanning": off,
            "/gcp-landingzone/dependabot": disabled,
            "/tarball": answer(tarball({})),
        }
    )
    rows = vulnerabilities.read(gh, ["health", "gcp-landingzone"])
    assert [(r["Repo"], r["Tool"], r["RuleId"]) for r in rows] == [
        ("health", "none", ""),
        ("gcp-landingzone", "off", "code scanning"),
        ("gcp-landingzone", "off", "Dependabot"),
    ]


def test_a_repo_with_one_source_off_is_recorded_as_partly_scanned() -> None:
    off = answer({"message": "no analysis found"}, 404)
    gh = github({"code-scanning": off, "dependabot": [], "tarball": answer(tarball({}))})
    rows = vulnerabilities.read(gh, ["health"])
    assert [(r["Tool"], r["RuleId"]) for r in rows] == [("off", "code scanning")]


def test_skips_in_config_files_take_the_comment_that_names_them() -> None:
    files = {
        ".checkov.yaml": "# CKV_GCP_2 costs money.\nskip-check:\n"
        "  - CKV_GCP_2\n  - CKV_GCP_3 # by hand\nother: CKV_GCP_9\n",
    }
    found = skips(files)
    assert [(s.rule, s.line, s.reason) for s in found] == [
        ("CKV_GCP_2", 3, "CKV_GCP_2 costs money."),
        ("CKV_GCP_3", 4, "by hand"),
    ]


def test_a_symlink_in_an_archive_is_not_read() -> None:
    gh = github({"tarball": answer(tarball({"a.tf": ""}, link="b.tf"))})
    sha, files = gh.files("health")
    assert (sha, list(files)) == ("abc1234", ["a.tf"])
