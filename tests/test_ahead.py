"""The overviews' reads, made at once."""

from __future__ import annotations

import logging
import threading
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor

import google.auth
import pytest
from fastapi.testclient import TestClient
from google.auth.credentials import AnonymousCredentials

from observability import google as google_source
from observability.api.main import create_app

from .conftest import FakeSource, sign_in
from .test_mcp import TOKEN, records

PATHS = ["/", "/apps/health", "/mcp"]


class Slow(FakeSource):
    """Notes how many reads were in progress at once."""

    def __init__(self) -> None:
        super().__init__()
        self.now = self.most = 0
        self.lock = threading.Lock()

    def _call(self, name: str) -> None:
        with self.lock:
            self.now += 1
            self.most = max(self.most, self.now)
        time.sleep(0.05)
        with self.lock:
            self.now -= 1
        super()._call(name)


def visit(source: FakeSource, path: str) -> None:
    with TestClient(create_app(source), base_url="https://testserver") as client:
        source.calls.clear()
        if path == "/mcp":
            records(client, "apps_overview")
        else:
            assert sign_in(client).get(path).status_code == 200


@pytest.fixture(autouse=True)
def token(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("MCP_TOKEN", TOKEN)


@pytest.mark.parametrize("path", PATHS)
def test_an_overviews_reads_are_made_at_once(path: str) -> None:
    source = Slow()
    visit(source, path)
    assert source.most >= 4


@pytest.mark.parametrize("path", PATHS)
def test_every_read_is_made_ahead(path: str, monkeypatch: pytest.MonkeyPatch) -> None:
    source = FakeSource()
    threads: list[str] = []
    call = source._call

    def noted(name: str) -> None:
        threads.append(f"{name} on {threading.current_thread().name}")
        call(name)

    monkeypatch.setattr(source, "_call", noted)
    visit(source, path)
    assert [t for t in threads if not t.split(" on ")[1].startswith("ahead")] == []


def test_a_failed_read_is_logged_once(caplog: pytest.LogCaptureFixture) -> None:
    source = FakeSource()
    source.refuse = {"deploys", "feed:costs"}
    with caplog.at_level(logging.WARNING):
        visit(source, "/")
    said = Counter(r.getMessage() for r in caplog.records if "read" in r.getMessage())
    assert said == {"read refused: 403 from deploys": 1, "read refused: 403 from feed:costs": 1}


def test_reads_at_once_open_one_session(monkeypatch: pytest.MonkeyPatch) -> None:
    opened: list[int] = []

    def default(scopes: list[str]) -> tuple[object, str]:
        opened.append(1)
        time.sleep(0.05)
        return AnonymousCredentials(), ""

    monkeypatch.setattr(google.auth, "default", default)
    google_source._open_session.cache_clear()
    with ThreadPoolExecutor(8) as pool:
        sessions = set(pool.map(lambda _: id(google_source.authorised_session()), range(8)))
    google_source._open_session.cache_clear()
    assert len(opened) == len(sessions) == 1
