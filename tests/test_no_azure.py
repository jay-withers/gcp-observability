"""The app must work in an Azure outage, so nothing it needs may come from Azure."""

from __future__ import annotations

import re
import tomllib
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SEARCHED = [
    "src",
    "terraform",
    "scripts",
    ".github",
    "Makefile",
    "Dockerfile",
    "pyproject.toml",
    "mise.toml",
    ".env.example",
    ".pre-commit-config.yaml",
]


def files() -> list[Path]:
    found: list[Path] = []
    for name in SEARCHED:
        path = ROOT / name
        assert path.exists(), name
        found += [path] if path.is_file() else path.rglob("*")
    return [p for p in found if p.is_file() and not {".terraform", "__pycache__"} & set(p.parts)]


def test_nothing_in_code_infrastructure_or_pipelines_mentions_azure() -> None:
    pattern = re.compile(r"azure|\bARM_[A-Z]|\baz (login|account)\b", re.IGNORECASE)
    hits = [
        f"{path.relative_to(ROOT)}:{number}"
        for path in files()
        for number, line in enumerate(path.read_text(errors="ignore").splitlines(), 1)
        if pattern.search(line)
    ]
    assert hits == []


def test_no_azure_package_is_installed() -> None:
    packages = [p["name"] for p in tomllib.loads((ROOT / "uv.lock").read_text())["package"]]
    assert [name for name in packages if name.startswith(("azure", "msal", "msrest"))] == []


@pytest.mark.parametrize(
    "workflow", ["terraform-deploy.yml", "container-apps-deploy.yml", "terraform-unlock.yml"]
)
def test_every_shared_workflow_that_can_sign_in_elsewhere_is_told_to_use_gcp(
    workflow: str,
) -> None:
    # These default to the other cloud when `cloud` is not given.
    calls = 0
    for path in (ROOT / ".github" / "workflows").glob("*.yml"):
        for job in re.split(r"\n(?=  [\w-]+:\n)", path.read_text()):
            if f"/{workflow}@" in job:
                calls += 1
                assert re.search(r"^\s+cloud: gcp$", job, re.MULTILINE), path.name
    assert calls
