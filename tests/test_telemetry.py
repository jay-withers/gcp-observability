"""Errors sent to Sentry, with a stand-in for it on localhost."""

from __future__ import annotations

import json
import logging
import os
import signal
import subprocess
import sys
import threading
import time
from collections.abc import Callable, Iterator
from pathlib import Path

import httpx2
import pytest
from appkit import csrf, secretmanager, sentry, testing
from fastapi.testclient import TestClient
from google.api_core.exceptions import NotFound

from observability import cli, errors, selfcheck, telemetry
from observability.api.main import create_app

from .conftest import PASSCODE, FakeSource, clear_caches, sign_in
from .fake_sentry import KEY, FakeSentry


@pytest.fixture
def fake(monkeypatch: pytest.MonkeyPatch) -> Iterator[FakeSentry]:
    monkeypatch.setenv("NO_PROXY", "127.0.0.1")
    fake = FakeSentry()
    yield fake
    fake.close()


@pytest.fixture(autouse=True)
def reset(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """Undo what appkit.sentry changes in the process."""
    monkeypatch.setattr(sys, "excepthook", sys.excepthook)
    monkeypatch.setattr(threading, "excepthook", threading.excepthook)
    names = ("observability", "appkit", "mcp.server.mcpserver")
    before = {name: list(logging.getLogger(name).handlers) for name in names}
    yield
    for name, handlers in before.items():
        logging.getLogger(name).handlers = handlers
    if sentry._reporter:
        sentry._reporter.client.close(timeout=0)
    sentry._reporter = None


@pytest.fixture
def deployed(monkeypatch: pytest.MonkeyPatch, fake: FakeSentry) -> FakeSentry:
    """Settings as on Cloud Run."""
    for name, value in {
        "K_SERVICE": "observability",
        "GCP_PROJECT": "test-project",
        "ENVIRONMENT": "staging",
        "IMAGE_TAG": "v1.2.3",
        "SENTRY_DSN": fake.dsn,
    }.items():
        monkeypatch.setenv(name, value)
    clear_caches()
    return fake


def test_a_crashed_page_is_one_event_with_nothing_from_the_request_or_the_logs_it_read(
    deployed: FakeSentry, source: FakeSource, monkeypatch: pytest.MonkeyPatch
) -> None:
    def broken(lines: list[errors.ErrorLine]) -> None:
        raise ValueError(f"can't group {lines[0].message}")

    monkeypatch.setattr(errors, "group", broken)
    telemetry.send_errors()
    with TestClient(create_app(source), base_url="https://testserver") as client:
        response = sign_in(client).get(
            "/apps/health/errors?q=query-value",
            headers={"User-Agent": "agent-value", "X-Forwarded-For": "203.0.113.9"},
        )
        assert response.status_code == 500
        cookies = list(client.cookies.values())
    assert len(deployed.events()) == 1
    (event,) = deployed.events()
    assert event["tags"] == {"service": "gcp-observability", "cloud": "gcp"}
    assert event["release"] == "gcp-observability@v1.2.3"
    assert event["environment"] == "staging"
    assert event["transaction"] == "GET /apps/{repo}/{view}"
    crash = event["exception"]["values"][-1]
    assert crash["type"] == "ValueError"
    assert crash["stacktrace"]["frames"][-1]["function"].endswith("broken")
    private = ["garmin sync exploded", "query-value", "agent-value", "203.0.113.9", "/apps/health"]
    assert cookies
    assert [value for value in [*private, *cookies] if value in deployed.raw()] == []


def test_a_page_is_timed_by_its_route_with_nothing_from_the_request(
    deployed: FakeSentry, source: FakeSource
) -> None:
    telemetry.send_errors()
    with TestClient(create_app(source), base_url="https://testserver") as client:
        sign_in(client).get("/apps/health?q=query-value", headers={"User-Agent": "agent-value"})
        client.get("/ready")
        client.get("/static/app.css")
        cookies = list(client.cookies.values())
    sent = [timing["transaction"] for timing in deployed.timings()]
    assert "GET /apps/{repo}" in sent
    assert [name for name in sent if "ready" in name or "static" in name] == []
    private = ["query-value", "agent-value", "/apps/health", PASSCODE]
    assert cookies
    assert [value for value in [*private, *cookies] if value in deployed.raw()] == []


@pytest.mark.parametrize("demo", [{"DEMO": "true"}, {"GCP_PROJECT": ""}], ids=["asked", "default"])
def test_demo_data_sends_nothing_and_leaves_the_secret_unread(
    deployed: FakeSentry, monkeypatch: pytest.MonkeyPatch, demo: dict[str, str]
) -> None:
    for name, value in demo.items():
        monkeypatch.setenv(name, value)
    clear_caches()
    reads: list[str] = []
    monkeypatch.setattr(
        secretmanager, "resolve_optional", lambda name, *, project: reads.append(name)
    )
    telemetry.send_errors()
    assert reads == []


def test_off_cloud_run_the_deployed_dsn_is_never_read(
    deployed: FakeSentry, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("SENTRY_DSN")
    monkeypatch.delenv("K_SERVICE")
    monkeypatch.setattr(secretmanager, "_access", lambda _name, _project: deployed.dsn)
    telemetry.send_errors()
    logging.getLogger("observability").error("half-edited")
    sentry.flush()
    assert deployed.events() == []


def test_off_cloud_run_a_dsn_set_by_hand_sends(
    deployed: FakeSentry, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("K_SERVICE")
    telemetry.send_errors()
    logging.getLogger("observability").error("asked for")
    sentry.flush()
    assert [event["logentry"]["message"] for event in deployed.events()] == ["asked for"]


def test_a_secret_that_cant_be_read_costs_one_warning_naming_only_the_reason(
    deployed: FakeSentry,
    source: FakeSource,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    def refuse(_name: str, _project: str) -> str:
        raise PermissionError(f"refused {deployed.dsn}")

    monkeypatch.delenv("SENTRY_DSN")
    monkeypatch.setattr(secretmanager, "_access", refuse)
    telemetry.send_errors()
    assert [(r.levelname, r.getMessage()) for r in caplog.records] == [
        ("WARNING", "Sentry is off: PermissionError")
    ]
    with TestClient(create_app(source), base_url="https://testserver") as client:
        assert client.get("/ready").status_code == 200
        assert sign_in(client).get("/").status_code == 200


@pytest.mark.parametrize(
    ("dsn", "warnings"),
    [
        ("", []),
        (f"not a dsn {KEY}", ["Sentry is off: BadDsn"]),
        (f"http://{KEY}@127.0.0.1:1/42", []),
    ],
    ids=["none", "bad", "down"],
)
def test_pages_work_without_a_usable_sentry_and_the_dsn_is_never_logged(
    deployed: FakeSentry,
    source: FakeSource,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    dsn: str,
    warnings: list[str],
) -> None:
    def broken(*_args: object) -> None:
        raise KeyError("unexpected shape")

    def no_version(_name: str, _project: str) -> str:
        raise NotFound("no version")

    monkeypatch.setattr(secretmanager, "_access", no_version)
    monkeypatch.setenv("SENTRY_DSN", dsn)
    clear_caches()
    source.runs = broken  # type: ignore[method-assign,assignment]
    telemetry.send_errors()
    with TestClient(create_app(source), base_url="https://testserver") as client:
        assert client.get("/ready").status_code == 200
        for path in ("/", "/jobs", "/errors"):
            assert sign_in(client).get(path).status_code == 200
    about_sentry = [r.getMessage() for r in caplog.records if "Sentry" in r.getMessage()]
    assert about_sentry == warnings
    assert {r.getMessage() for r in caplog.records if r.levelno > logging.WARNING} == {
        "read failed"
    }
    assert KEY not in caplog.text


def cookies_of(response: httpx2.Response) -> str:
    return "; ".join(f"{name}={value}" for name, value in response.cookies.items())


def served(tmp_path: Path, dsn: str) -> tuple[list[dict[str, str]], float]:
    """Serve as Cloud Run does, open a page whose read breaks, and stop it with SIGTERM.

    Returns what it logged, and how many seconds it took to stop.
    """
    port, output = testing.free_port(), tmp_path / "output"
    env = {
        "K_SERVICE": "observability",
        "GCP_PROJECT": "test-project",
        "SENTRY_DSN": dsn,
        "NO_PROXY": "127.0.0.1",
    }
    with output.open("w") as out:
        process = subprocess.Popen(
            [testing.console_script("observability"), "serve", "--port", str(port)],
            env={**os.environ, **env},
            stdout=out,
            stderr=subprocess.STDOUT,
        )
        try:
            until = time.monotonic() + 30
            # trust_env: never through a proxy.
            with httpx2.Client(base_url=f"http://127.0.0.1:{port}", trust_env=False) as client:
                while time.monotonic() < until and process.poll() is None:
                    try:
                        login = client.get("/login")
                        break
                    except httpx2.TransportError:
                        time.sleep(0.05)
                else:
                    pytest.fail(f"it never answered: {output.read_text()}")
                # By hand: a client keeps a Secure cookie off http.
                done = client.post(
                    "/login",
                    data={"passcode": PASSCODE, "csrf_token": csrf.token_in(login.text)},
                    headers={"Cookie": cookies_of(login)},
                )
                page = client.get("/errors", headers={"Cookie": cookies_of(done)})
                assert page.status_code == 200
            stopping = time.monotonic()
            process.send_signal(signal.SIGTERM)
            assert process.wait(timeout=30) == 0, output.read_text()
            seconds = time.monotonic() - stopping
        finally:
            process.kill()
            process.wait()
    return [json.loads(line) for line in output.read_text().splitlines()], seconds


@pytest.fixture
def slow() -> Iterator[Callable[[float], FakeSentry]]:
    """Starts a stand-in that takes so many seconds to answer."""
    started: list[FakeSentry] = []

    def start(seconds: float) -> FakeSentry:
        started.append(FakeSentry(seconds))
        return started[-1]

    yield start
    for fake in started:
        fake.close()


def test_what_is_still_being_sent_arrives_when_cloud_run_stops_the_app(
    tmp_path: Path, slow: Callable[[float], FakeSentry]
) -> None:
    fake = slow(1)
    served(tmp_path, fake.dsn)
    assert [event["logentry"]["message"] for event in fake.events()] == ["read failed"]


def test_a_sentry_that_hangs_holds_up_stopping_only_for_the_one_flush(
    tmp_path: Path, slow: Callable[[float], FakeSentry]
) -> None:
    _, seconds = served(tmp_path, slow(20).dsn)
    assert seconds < telemetry.FLUSH_SECONDS + 2


def test_a_dead_sentry_adds_no_error_to_the_logs_and_the_dsn_stays_out_of_them(
    tmp_path: Path,
) -> None:
    lines, _ = served(tmp_path, f"http://{KEY}@127.0.0.1:{testing.free_port()}/42")
    # This app's own Errors page counts lines at ERROR.
    assert [line["logger"] for line in lines if line["severity"] not in ("INFO", "WARNING")] == [
        "observability.api.page"
    ]
    assert KEY not in json.dumps(lines)


def test_a_line_logged_as_the_app_fails_to_start_is_sent(
    deployed: FakeSentry,
    slow: Callable[[float], FakeSentry],
    source: FakeSource,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fake = slow(0.5)
    monkeypatch.setenv("SENTRY_DSN", fake.dsn)
    clear_caches()
    telemetry.send_errors()
    app = create_app(source)
    monkeypatch.delenv("APP_PASSCODE")
    monkeypatch.setenv("GCP_PROJECT", "")
    clear_caches()
    logging.getLogger("observability").error("starting")
    with pytest.raises(RuntimeError, match="APP-PASSCODE"), TestClient(app):
        pass
    assert [event["logentry"]["message"] for event in fake.events()] == ["starting"]


def test_the_selfcheck_sends_nothing(
    deployed: FakeSentry, source: FakeSource, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(selfcheck, "make_source", lambda _cfg: source)
    source.refuse = {"runs"}
    assert cli.main(["selfcheck"]) == 1
    sentry.flush()
    assert deployed.events() == []


def test_importing_the_app_sends_nothing(fake: FakeSentry) -> None:
    code = """
import logging
from appkit import sentry
import observability.api.main
logging.getLogger("observability").error("imported")
sentry.flush()
"""
    env = {"GCP_PROJECT": "test-project", "SENTRY_DSN": fake.dsn}
    subprocess.run([sys.executable, "-c", code], env={**os.environ, **env}, check=True)
    assert fake.events() == []


def call_tool(client: TestClient, tool: str, **arguments: object) -> httpx2.Response:
    return client.post(
        "/mcp",
        json={
            "jsonrpc": "2.0",
            "id": 1,
            "method": "tools/call",
            "params": {"name": tool, "arguments": arguments},
        },
        headers={"Accept": "application/json", "Authorization": "Bearer test-mcp-token"},
    )


def test_a_crashed_mcp_tool_is_one_event_without_its_arguments_or_the_exceptions_text(
    deployed: FakeSentry, source: FakeSource, monkeypatch: pytest.MonkeyPatch
) -> None:
    def broken(lines: list[errors.ErrorLine]) -> None:
        raise ValueError(f"can't group {lines[0].message}")

    monkeypatch.setenv("MCP_TOKEN", "test-mcp-token")
    monkeypatch.setattr(errors, "group", broken)
    telemetry.send_errors()
    with TestClient(create_app(source), base_url="https://testserver") as client:
        response = call_tool(client, "errors", scope="health", days=3)
        assert response.json()["result"]["isError"] is True
    assert len(deployed.events()) == 1
    (event,) = deployed.events()
    assert event["logentry"] == {"message": "Tool %r raised an unexpected exception"}
    crash = event["exception"]["values"][0]
    assert crash["type"] == "ValueError"
    assert crash["stacktrace"]["frames"][-1]["function"].endswith("broken")
    assert "garmin sync exploded" not in deployed.raw()
    assert '"health"' not in deployed.raw()


@pytest.mark.parametrize(
    ("tool", "arguments"),
    [
        ("errors", {"scope": "health", "days": 99}),
        ("errors", {"scope": "no-such-app"}),
        ("no_such_tool", {}),
    ],
    ids=["invalid", "unknown app", "unknown tool"],
)
def test_what_a_caller_gets_wrong_at_mcp_makes_no_event(
    deployed: FakeSentry,
    source: FakeSource,
    monkeypatch: pytest.MonkeyPatch,
    tool: str,
    arguments: dict[str, object],
) -> None:
    monkeypatch.setenv("MCP_TOKEN", "test-mcp-token")
    telemetry.send_errors()
    with TestClient(create_app(source), base_url="https://testserver") as client:
        answer = call_tool(client, tool, **arguments).json()
        assert "error" in answer or answer["result"]["isError"] is True
    assert deployed.events() == []
