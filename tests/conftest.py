"""Fixtures shared by the suite: no test reaches Google Cloud."""

from __future__ import annotations

from collections.abc import Iterator
from datetime import UTC, datetime, timedelta

import pytest
from appkit import csrf
from fastapi.testclient import TestClient

from observability import settings as settings_module
from observability.api import deps
from observability.api.main import create_app
from observability.model import (
    DeployLog,
    ErrorLine,
    ErrorLog,
    FeedRun,
    OpsLog,
    Revision,
    Run,
    Traffic,
)
from observability.sources import Refused

PASSCODE = "test-passcode"


def now() -> datetime:
    return datetime.now(UTC)


def deploy_row(repo: str = "health", /, **changes: object) -> dict[str, object]:
    """A `deployments` payload as jay-withers/workflows writes it."""
    row: dict[str, object] = {
        "TimeGenerated": (now() - timedelta(hours=2)).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "Repo": repo,
        "App": repo,
        "Environment": "dev",
        "Version": "v1.2.3",
        "PreviousVersion": "v1.2.2",
        "Outcome": "success",
        "Trigger": "manual",
        "CommitSha": "0123456789abcdef",
        "RunUrl": f"https://github.com/jay-withers/{repo}/actions/runs/42",
        "LeadTimeSec": 600,
    }
    return {**row, **changes}


def feed_run(rows: list[dict[str, object]], age_hours: float = 2) -> FeedRun:
    return FeedRun(
        rows,
        now() - timedelta(hours=age_hours),
        "https://github.com/jay-withers/gcp-observability/actions/runs/9/attempts/1",
    )


def stamp(**ago: float) -> str:
    return (now() - timedelta(**ago)).strftime("%Y-%m-%dT%H:%M:%SZ")


def cost_row(days_ago: int = 1, **changes: object) -> dict[str, object]:
    row: dict[str, object] = {
        "Day": (now() - timedelta(days=days_ago)).date().isoformat(),
        "Project": "jaywithers-health-dev",
        "Service": "Cloud Run",
        "Sku": "CPU time",
        "Currency": "GBP",
        "Cost": 1.25,
        "Gross": 2.0,
    }
    return {**row, **changes}


def finding(**changes: object) -> dict[str, object]:
    row: dict[str, object] = {
        "Repo": "health",
        "Tool": "trivy",
        "Severity": "critical",
        "State": "open",
        "RuleId": "CVE-2026-1111",
        "CveId": "CVE-2026-1111",
        "Package": "libexpat",
        "Fixable": True,
        "Location": "Dockerfile:1",
        "Summary": "expat overflow",
        "AlertUrl": "https://github.com/jay-withers/health/security/code-scanning/1",
        "CreatedAt": stamp(days=9),
    }
    return {**row, **changes}


def change(**changes: object) -> dict[str, object]:
    row: dict[str, object] = {
        "Repo": "health",
        "Kind": "feat",
        "Summary": "feat: log a swim (#7)",
        "Severity": "",
        "Version": "v1.2.3",
        "StartedAt": None,
        "HappenedAt": stamp(days=2),
        "ReleasedAt": stamp(days=2),
        "Url": "https://github.com/jay-withers/health/pull/7",
    }
    return {**row, **changes}


class FakeSource:
    """Fixed data for both apps; a method named in `refuse` raises as a 403 would."""

    def __init__(self) -> None:
        self.refuse: set[str] = set()
        self.calls: list[str] = []
        self.rows = [deploy_row()]
        self.cut = False
        self.feeds = {
            "costs": feed_run(
                [
                    cost_row(),
                    cost_row(Project="jaywithers-platform", Service="Artifact Registry", Cost=0.5),
                ]
            ),
            "vulnerabilities": feed_run([finding()]),
            "delivery": feed_run([change()]),
        }
        self.checks = [
            {
                "TimeGenerated": stamp(hours=3),
                "Kind": "cost-feed",
                "Name": "costs",
                "Status": "ok",
                "Detail": "Read and recorded.",
                "RunUrl": "https://github.com/jay-withers/gcp-observability/actions/runs/8",
            }
        ]

    def _call(self, name: str) -> None:
        self.calls.append(name)
        if name in self.refuse:
            raise Refused(f"403 from {name}")

    def deploys(self, since: datetime) -> DeployLog:
        self._call("deploys")
        return DeployLog(self.rows, truncated=self.cut)

    def revisions(self, app: settings_module.App) -> list[Revision]:
        self._call("revisions")
        return [Revision(f"{app.service}-00007-abc", "v7.7.7", now() - timedelta(hours=3))]

    def runs(self, app: settings_module.App) -> list[Run]:
        self._call("runs")
        if app.repo != "health":
            return []
        created = now() - timedelta(hours=5)
        return [
            Run("health-backup", "health-backup-fail1", "failed", created, 30.0),
            Run("health-garmin", "health-garmin-ok1", "succeeded", created, 61.0),
        ]

    def feed(self, name: str, since: datetime) -> FeedRun:
        self._call(f"feed:{name}")
        return self.feeds[name]

    def ops(self, since: datetime) -> OpsLog:
        self._call("ops")
        return OpsLog(self.checks, truncated=self.cut)

    def errors_outside(self, since: datetime, projects: tuple[str, ...]) -> ErrorLog:
        self._call("errors")
        line = ErrorLine(now() - timedelta(hours=1), "jaywithers-platform", "ghcr", "ERROR pull")
        return ErrorLog([line], truncated=False)

    def errors(self, since: datetime, project: str | None) -> ErrorLog:
        self._call("errors")
        lines = [
            ErrorLine(
                now() - timedelta(hours=1),
                "jaywithers-health-dev",
                "health",
                "ERROR garmin sync exploded",
            )
        ]
        return ErrorLog([x for x in lines if project in (None, x.project)], truncated=False)

    def requests(self, app: settings_module.App, since: datetime) -> Traffic:
        self._call("requests")
        today = now().date()
        return Traffic({today: {"2xx": 990, "5xx": 10}}, [(0.0, 500.0, 990), (1500.0, 2000.0, 10)])

    def ping(self) -> None:
        self._call("ping")


def clear_caches() -> None:
    settings_module.settings.cache_clear()
    settings_module.secret.cache_clear()
    settings_module.optional_secret.cache_clear()


@pytest.fixture(autouse=True)
def environment(monkeypatch: pytest.MonkeyPatch, tmp_path) -> Iterator[None]:
    """Settings from this environment only: no developer's `.env`, shell or credentials."""
    monkeypatch.chdir(tmp_path)
    for name in (
        "GCP_PROJECT",
        "DEMO",
        "IMAGE_TAG",
        "K_SERVICE",
        "CLOUD_RUN_JOB",
        "ENVIRONMENT",
        "BASE_URL",
        "GOOGLE_SIGN_IN",
        "OTLP_ENDPOINT",
        "OTLP_TOKEN",
    ):
        monkeypatch.delenv(name, raising=False)
    # A failed read of GOOGLE-SIGN-IN is remembered for a minute, across tests.
    monkeypatch.setattr(deps.google, "_retry_at", 0.0)
    monkeypatch.setenv("APP_PASSCODE", PASSCODE)
    # Anything that does look for credentials finds none.
    monkeypatch.setenv("GOOGLE_APPLICATION_CREDENTIALS", str(tmp_path / "no-such-key.json"))
    monkeypatch.setenv("CLOUDSDK_CONFIG", str(tmp_path / "no-gcloud"))
    monkeypatch.setenv("NO_GCE_CHECK", "true")
    monkeypatch.setenv("GCE_METADATA_HOST", "127.0.0.1:1")
    clear_caches()
    yield
    clear_caches()


@pytest.fixture
def source() -> FakeSource:
    return FakeSource()


def sign_in(client: TestClient) -> TestClient:
    page = client.get("/login")
    response = client.post(
        "/login",
        data={"passcode": PASSCODE, "csrf_token": csrf.token_in(page.text)},
        follow_redirects=False,
    )
    assert response.status_code == 303
    return client


@pytest.fixture
def anonymous(source: FakeSource) -> TestClient:
    # https: the session cookie is Secure, and over http it is never sent back.
    return TestClient(create_app(source), base_url="https://testserver")


@pytest.fixture
def client(anonymous: TestClient) -> TestClient:
    return sign_in(anonymous)
