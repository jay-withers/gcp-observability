"""The console script and its selfcheck."""

from __future__ import annotations

import inspect
import logging
from typing import Any

import pytest
import uvicorn
from appkit.telemetry import flush

from observability import cli, selfcheck
from observability.settings import settings

from .conftest import FakeSource


def test_serve_runs_the_app(monkeypatch: pytest.MonkeyPatch) -> None:
    started: dict[str, object] = {}
    monkeypatch.setattr(uvicorn, "run", lambda app, **kwargs: started.update(app=app, **kwargs))
    assert cli.main(["serve", "--port", "1234"]) == 0
    assert (started["app"], started["port"]) == ("observability.api.main:serving", 1234)
    assert started["factory"] is True


def test_a_slow_request_leaves_time_to_flush_before_cloud_run_kills_the_app(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    started: dict[str, Any] = {}
    monkeypatch.setattr(uvicorn, "run", lambda app, **kwargs: started.update(kwargs))
    cli.main(["serve"])
    flush_seconds = inspect.signature(flush).parameters["timeout_millis"].default / 1000
    assert (started.get("timeout_graceful_shutdown") or 10) + flush_seconds < 10


def test_selfcheck_reads_every_source_and_fails_on_a_refusal(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    fake = FakeSource()
    monkeypatch.setattr(selfcheck, "make_source", lambda _cfg: fake)
    with caplog.at_level(logging.INFO):
        assert selfcheck.run() == 0
    feeds = {"feed:costs", "feed:vulnerabilities", "feed:delivery", "ops"}
    assert {"ping", "runs", "revisions", "requests", *feeds} <= set(fake.calls)
    fake.refuse = {"runs"}
    assert cli.main(["selfcheck"]) == 1


def test_a_malformed_environment_is_refused_at_startup(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ENVIRONMENT", 'dev" OR true')
    settings.cache_clear()
    with pytest.raises(ValueError, match="ENVIRONMENT"):
        settings()
