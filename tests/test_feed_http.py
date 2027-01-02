"""The one call the feeds make everything with."""

from __future__ import annotations

import email.message
import io
import urllib.error
import urllib.request
import urllib.response
from http.client import IncompleteRead
from typing import Any, ClassVar

import pytest

from observability.feeds.http import FeedError, fetch


class Answer(io.BytesIO):
    status = 200
    headers: ClassVar = {"Link": "x"}


def test_the_token_is_not_carried_over_a_redirect(monkeypatch: pytest.MonkeyPatch) -> None:
    sent: list[Any] = []

    def open_(_: Any, request: urllib.request.Request, **_kw: Any) -> Answer:
        sent.append(request)
        return Answer(b'{"a": 1}')

    monkeypatch.setattr(urllib.request.OpenerDirector, "open", open_)
    response = fetch("POST", "https://example.test/x", token="t", body={"q": 1})
    assert (response.status, response.json()) == (200, {"a": 1})
    [request] = sent
    assert request.unredirected_hdrs["Authorization"] == "Bearer t"
    assert "Authorization" not in request.headers
    assert request.data == b'{"q": 1}'


def test_an_error_status_is_a_response(monkeypatch: pytest.MonkeyPatch) -> None:
    def open_(_: Any, request: urllib.request.Request, **_kw: Any) -> Answer:
        raise urllib.error.HTTPError(request.full_url, 403, "no", {}, io.BytesIO(b"{}"))  # type: ignore[arg-type]

    monkeypatch.setattr(urllib.request.OpenerDirector, "open", open_)
    assert fetch("GET", "https://example.test/x", token="t", accept="a/b").status == 403


def test_a_token_is_never_sent_unencrypted() -> None:
    with pytest.raises(FeedError):
        fetch("GET", "http://example.test/", token="t")


class Network:
    """Answers each URL from a table, in place of the real https connection."""

    def __init__(
        self, monkeypatch: pytest.MonkeyPatch, answers: dict[str, tuple[int, str]]
    ) -> None:
        self.seen: list[urllib.request.Request] = []

        def https_open(_: Any, request: urllib.request.Request) -> Any:
            self.seen.append(request)
            status, location = answers[request.full_url]
            headers = email.message.Message()
            if location:
                headers["Location"] = location
            found = urllib.response.addinfourl(
                io.BytesIO(b"log"), headers, request.full_url, status
            )
            found.msg = "x"  # type: ignore[attr-defined]
            return found

        monkeypatch.setattr(urllib.request.HTTPSHandler, "https_open", https_open)
        monkeypatch.setattr(urllib.request.HTTPHandler, "http_open", https_open)


def test_a_redirect_is_followed_without_the_token(monkeypatch: pytest.MonkeyPatch) -> None:
    there = "https://logs.example/signed?sig=1"
    network = Network(monkeypatch, {"https://api.example/logs": (302, there), there: (200, "")})
    assert fetch("GET", "https://api.example/logs", token="t").body == b"log"
    assert [r.full_url for r in network.seen] == ["https://api.example/logs", there]
    assert network.seen[1].get_header("Authorization") is None


def test_a_redirect_to_an_unencrypted_address_is_not_followed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    there = "http://logs.example/signed?sig=1"
    network = Network(monkeypatch, {"https://api.example/logs": (302, there), there: (200, "")})
    with pytest.raises(FeedError) as raised:
        fetch("GET", "https://api.example/logs", token="t")
    assert "sig" not in str(raised.value)
    assert [r.full_url for r in network.seen] == ["https://api.example/logs"]


@pytest.mark.parametrize(
    "error", [urllib.error.URLError("down: k3y"), TimeoutError("k3y"), IncompleteRead(b"k3y")]
)
def test_no_answer_is_a_feed_error_that_repeats_nothing(
    monkeypatch: pytest.MonkeyPatch, error: Exception
) -> None:
    def open_(_: Any, request: urllib.request.Request, **_kw: Any) -> Answer:
        raise error

    monkeypatch.setattr(urllib.request.OpenerDirector, "open", open_)
    with pytest.raises(FeedError) as raised:
        fetch("GET", "https://example.test/x?sig=s1g", token="t0ken")
    said = str(raised.value)
    assert "example.test" in said
    assert not any(secret in said for secret in ("k3y", "s1g", "t0ken"))


def test_raw_bytes_go_as_they_are_under_the_scheme_asked_for(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    sent: list[urllib.request.Request] = []

    def open_(_: Any, request: urllib.request.Request, **_kw: Any) -> Answer:
        sent.append(request)
        return Answer(b"{}")

    monkeypatch.setattr(urllib.request.OpenerDirector, "open", open_)
    fetch("POST", "https://example.test/x", token="sentry_key=k", scheme="Sentry", body=b"a\nb")
    [request] = sent
    assert request.data == b"a\nb"
    assert request.unredirected_hdrs["Authorization"] == "Sentry sentry_key=k"


def test_only_the_end_of_a_long_answer_is_kept(monkeypatch: pytest.MonkeyPatch) -> None:
    asked: list[int | None] = []

    class Long(Answer):
        def read(self, size: int | None = -1) -> bytes:
            asked.append(size)
            return super().read(size)

    def open_(_: Any, request: urllib.request.Request, **_kw: Any) -> Answer:
        return Long(b"0123456789" * 3 + b"the end")

    monkeypatch.setattr(urllib.request.OpenerDirector, "open", open_)
    assert fetch("GET", "https://example.test/log", token="t", last=10).body == b"789the end"
    assert set(asked) == {10}
