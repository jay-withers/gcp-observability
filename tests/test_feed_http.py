"""The one call the feeds make everything with."""

from __future__ import annotations

import io
import urllib.error
import urllib.request
from typing import Any, ClassVar

import pytest

from observability.feeds.http import FeedError, fetch


class Answer(io.BytesIO):
    status = 200
    headers: ClassVar = {"Link": "x"}


def test_the_token_is_not_carried_over_a_redirect(monkeypatch: pytest.MonkeyPatch) -> None:
    sent: list[Any] = []

    def urlopen(request: urllib.request.Request, timeout: float) -> Answer:
        sent.append(request)
        return Answer(b'{"a": 1}')

    monkeypatch.setattr(urllib.request, "urlopen", urlopen)
    response = fetch("POST", "https://example.test/x", token="t", body={"q": 1})
    assert (response.status, response.json()) == (200, {"a": 1})
    [request] = sent
    assert request.unredirected_hdrs["Authorization"] == "Bearer t"
    assert "Authorization" not in request.headers
    assert request.data == b'{"q": 1}'


def test_an_error_status_is_a_response(monkeypatch: pytest.MonkeyPatch) -> None:
    def urlopen(request: urllib.request.Request, timeout: float) -> Answer:
        raise urllib.error.HTTPError(request.full_url, 403, "no", {}, io.BytesIO(b"{}"))  # type: ignore[arg-type]

    monkeypatch.setattr(urllib.request, "urlopen", urlopen)
    assert fetch("GET", "https://example.test/x", token="t", accept="a/b").status == 403


def test_a_token_is_never_sent_unencrypted() -> None:
    with pytest.raises(FeedError):
        fetch("GET", "http://example.test/", token="t")
