"""A stand-in for the HTTP APIs the feeds call."""

from __future__ import annotations

import json
from typing import Any

from observability.feeds.http import Response


def answer(body: Any, status: int = 200, **headers: str) -> Response:
    raw = body if isinstance(body, bytes) else json.dumps(body).encode()
    return Response(status, headers, raw)


class FakeApi:
    """Answers by the longest matching URL fragment; unmatched calls fail the test.

    An answer may be a function of the method and body.
    """

    def __init__(self, routes: dict[str, Any] | None = None) -> None:
        self.routes: dict[str, Any] = routes or {}
        self.sent: list[tuple[str, str, Any]] = []
        self.tokens: set[str] = set()

    def __call__(
        self,
        method: str,
        url: str,
        *,
        token: str,
        body: Any = None,
        accept: str | None = None,
        scheme: str = "Bearer",
        last: int = 0,
    ) -> Response:
        self.sent.append((method, url, body))
        self.tokens.add(token)
        matches = [fragment for fragment in self.routes if fragment in url]
        assert matches, f"unexpected call: {method} {url}"
        found = self.routes[max(matches, key=len)]
        if callable(found):
            found = found(method, body)
        return found if isinstance(found, Response) else answer(found)

    def written(self, log: str) -> list[dict[str, Any]]:
        """The payloads written to one log, in order."""
        return [
            entry["jsonPayload"]
            for _, url, body in self.sent
            if url.endswith("entries:write") and body["logName"].endswith(f"/logs/{log}")
            for entry in body["entries"]
        ]
