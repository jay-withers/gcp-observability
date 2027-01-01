"""Traces and logs sent over OTLP, to a receiver on localhost."""

from __future__ import annotations

import json
import logging
import os
import signal
import subprocess
import sys
import time
import urllib.request
from collections.abc import Iterator
from pathlib import Path

import pytest
import requests
from appkit import telemetry as kit
from appkit import testing
from fastapi import FastAPI
from fastapi.testclient import TestClient
from opentelemetry import propagate
from opentelemetry.instrumentation.requests import RequestsInstrumentor

from observability import cli, google, selfcheck, telemetry
from observability.api.main import create_app

from .conftest import clear_caches, sign_in
from .otlp import Receiver

TOKEN = "zz-otlp-token"


@pytest.fixture
def receiver(monkeypatch: pytest.MonkeyPatch) -> Iterator[Receiver]:
    monkeypatch.setenv("NO_PROXY", "127.0.0.1")
    receiver = Receiver()
    yield receiver
    receiver.close()


@pytest.fixture(autouse=True)
def reset(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """Undo what appkit.telemetry changes in the process."""
    monkeypatch.setenv("OTEL_SEMCONV_STABILITY_OPT_IN", "")
    monkeypatch.setenv("OTEL_EXPORTER_OTLP_TIMEOUT", "1")
    textmap = propagate.get_global_textmap()
    before = {name: list(logging.getLogger(name).handlers) for name in ("observability", "appkit")}
    yield
    propagate.set_global_textmap(textmap)
    for name, handlers in before.items():
        logging.getLogger(name).handlers = handlers
    if RequestsInstrumentor().is_instrumented_by_opentelemetry:
        RequestsInstrumentor().uninstrument()
    for provider in kit._providers:
        provider.shutdown()
    kit._providers = ()
    kit._requests_traced = False


@pytest.fixture
def deployed(monkeypatch: pytest.MonkeyPatch, receiver: Receiver) -> Receiver:
    """Settings as on Cloud Run, with the receiver standing in for the Google APIs too."""
    for name, value in {
        "GCP_PROJECT": "test-project",
        "IMAGE_TAG": "v1.2.3",
        "OTLP_ENDPOINT": receiver.url,
        "OTLP_TOKEN": TOKEN,
    }.items():
        monkeypatch.setenv(name, value)
    clear_caches()
    monkeypatch.setattr(google, "LOGGING", f"{receiver.url}/logging")
    monkeypatch.setattr(google, "RUN", f"{receiver.url}/run")
    monkeypatch.setattr(google, "MONITORING", f"{receiver.url}/monitoring")
    return receiver


def exporting_app() -> FastAPI:
    app = create_app(
        google.GoogleSource(
            requests.Session, project="test-project", region="europe-west1", environment="dev"
        )
    )
    telemetry.export(app)
    return app


def test_page_requests_their_google_calls_and_the_apps_lines_are_sent(deployed: Receiver) -> None:
    with TestClient(exporting_app(), base_url="https://testserver") as client:
        sign_in(client).get("/errors")
        logging.getLogger("appkit.health").warning("from appkit")
        logging.getLogger("observability.api.page").warning("from the app")
        logging.getLogger("httpx").warning("from a library")
    kit.flush()
    spans = deployed.spans()
    assert {"GET /errors", "POST 127.0.0.1"} <= set(spans)
    assert spans["GET /errors"]["http.response.status_code"] == 200
    assert spans["POST 127.0.0.1"]["trace"] == spans["GET /errors"]["trace"]
    lines = deployed.lines()
    assert ("appkit.health", "from appkit") in lines
    assert ("observability.api.page", "from the app") in lines
    assert "httpx" not in {name for name, _ in lines}
    assert set(deployed.keys) == {TOKEN}
    for resource in deployed.resources():
        assert resource == {
            "service.name": "gcp-observability",
            "service.version": "v1.2.3",
            "cloud.provider": "gcp",
        }


@pytest.mark.parametrize("demo", [{"DEMO": "true"}, {"GCP_PROJECT": ""}], ids=["asked", "default"])
def test_demo_data_sends_nothing_and_leaves_the_secret_unread(
    deployed: Receiver, monkeypatch: pytest.MonkeyPatch, demo: dict[str, str]
) -> None:
    for name, value in demo.items():
        monkeypatch.setenv(name, value)
    clear_caches()
    reads: list[str] = []
    monkeypatch.setattr(telemetry, "optional_secret", reads.append)
    telemetry.export(FastAPI())
    assert reads == []
    assert kit._providers == ()


def test_no_endpoint_sends_nothing_and_leaves_the_secret_unread(
    deployed: Receiver, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("OTLP_ENDPOINT", "")
    clear_caches()
    reads: list[str] = []
    monkeypatch.setattr(telemetry, "optional_secret", reads.append)
    telemetry.export(FastAPI())
    assert reads == []


def test_a_secret_with_no_version_sends_nothing(
    deployed: Receiver, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    monkeypatch.setattr(telemetry, "optional_secret", lambda _name: None)
    telemetry.export(FastAPI())
    assert kit._providers == ()
    assert caplog.records == []


def test_a_secret_that_cant_be_read_costs_one_warning_naming_only_the_reason(
    deployed: Receiver, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    def refuse(_name: str) -> str:
        raise PermissionError(f"refused {TOKEN}")

    monkeypatch.setattr(telemetry, "optional_secret", refuse)
    app = create_app()
    telemetry.export(app)
    assert [(r.levelname, r.getMessage()) for r in caplog.records] == [
        ("WARNING", "telemetry is off: PermissionError")
    ]
    with TestClient(app, base_url="https://testserver") as client:
        assert client.get("/login").status_code == 200


def served(tmp_path: Path, endpoint: str) -> list[dict[str, str]]:
    """Serve as Cloud Run does, open a page, stop it with SIGTERM, and return what it logged."""
    port, output = testing.free_port(), tmp_path / "output"
    env = {
        "K_SERVICE": "observability",
        "GCP_PROJECT": "test-project",
        "OTLP_ENDPOINT": endpoint,
        "OTLP_TOKEN": TOKEN,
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
            while time.monotonic() < until and process.poll() is None:
                try:
                    with urllib.request.urlopen(f"http://127.0.0.1:{port}/login") as page:
                        assert page.status == 200
                    break
                except OSError:
                    time.sleep(0.05)
            process.send_signal(signal.SIGTERM)
            # Cloud Run kills it after 10 seconds.
            assert process.wait(timeout=10) == 0, output.read_text()
        finally:
            process.kill()
            process.wait()
    return [json.loads(line) for line in output.read_text().splitlines()]


def test_what_is_buffered_is_sent_when_cloud_run_stops_the_app(
    tmp_path: Path, receiver: Receiver
) -> None:
    lines = served(tmp_path, receiver.url)
    assert "GET /login" in receiver.spans()
    # The Google button's read fails here, and its warning still reaches stdout as JSON.
    (warning,) = [line for line in lines if line["logger"] == "appkit.googlesignin"]
    assert (warning["logger"], warning["message"]) in receiver.lines()
    assert warning["severity"] == "WARNING"


def test_what_is_buffered_is_sent_even_when_the_app_fails_to_start(
    deployed: Receiver, monkeypatch: pytest.MonkeyPatch
) -> None:
    app = exporting_app()
    monkeypatch.delenv("APP_PASSCODE")
    monkeypatch.setenv("GCP_PROJECT", "")
    clear_caches()
    logging.getLogger("observability").warning("starting")
    with pytest.raises(RuntimeError, match="APP-PASSCODE"), TestClient(app):
        pass
    assert ("observability", "starting") in deployed.lines()


def test_a_dead_receiver_breaks_no_page_and_logs_no_error(
    tmp_path: Path, deployed: Receiver, monkeypatch: pytest.MonkeyPatch
) -> None:
    dead = f"http://127.0.0.1:{testing.free_port()}"
    monkeypatch.setenv("OTLP_ENDPOINT", dead)
    clear_caches()
    with TestClient(exporting_app(), base_url="https://testserver") as client:
        assert client.get("/ready").status_code == 200
        assert sign_in(client).get("/errors").status_code == 200

    lines = served(tmp_path, dead)
    failed = [line for line in lines if line["logger"].startswith("opentelemetry.")]
    assert failed
    # This app's own Errors page counts lines at ERROR.
    assert {line["severity"] for line in failed} == {"WARNING"}
    assert TOKEN not in json.dumps(lines)


def test_the_selfcheck_sends_nothing(deployed: Receiver, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(selfcheck, "checks", lambda: [])
    assert cli.main(["selfcheck"]) == 0
    assert kit._providers == ()


def test_importing_the_app_sends_nothing(receiver: Receiver) -> None:
    code = (
        "import observability.api.main; from appkit import telemetry; print(telemetry._providers)"
    )
    env = {"GCP_PROJECT": "test-project", "OTLP_ENDPOINT": receiver.url, "OTLP_TOKEN": TOKEN}
    done = subprocess.run(
        [sys.executable, "-c", code], env={**os.environ, **env}, capture_output=True, text=True
    )
    assert done.stdout.strip() == "()", done.stderr
