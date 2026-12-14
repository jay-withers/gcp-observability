"""One authenticated HTTPS call, and errors that never repeat what came back."""

from __future__ import annotations

import json
import urllib.error
import urllib.request
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any, Protocol

TIMEOUT_SECONDS = 90


class FeedError(Exception):
    """Its message is printed in a public run log: a URL and a status, never a body."""


@dataclass(frozen=True)
class Response:
    status: int
    headers: Mapping[str, str]
    body: bytes

    def json(self) -> Any:
        return json.loads(self.body)


class Fetch(Protocol):
    def __call__(
        self,
        method: str,
        url: str,
        *,
        token: str,
        body: Any = None,
        accept: str | None = None,
    ) -> Response: ...


def fetch(
    method: str, url: str, *, token: str, body: Any = None, accept: str | None = None
) -> Response:
    if not url.startswith("https://"):
        raise FeedError("refusing a URL that isn't https")
    data = None if body is None else json.dumps(body).encode()
    request = urllib.request.Request(url, data=data, method=method)  # noqa: S310
    # Unredirected: GitHub's archive links redirect to a host that needs no token of ours.
    request.add_unredirected_header("Authorization", f"Bearer {token}")
    if data is not None:
        request.add_header("Content-Type", "application/json")
    if accept:
        request.add_header("Accept", accept)
    try:
        with urllib.request.urlopen(request, timeout=TIMEOUT_SECONDS) as response:  # noqa: S310
            return Response(response.status, dict(response.headers), response.read())
    except urllib.error.HTTPError as exc:
        with exc:
            return Response(exc.code, dict(exc.headers), exc.read())


def expect(response: Response, url: str) -> Response:
    if response.status != 200:
        raise FeedError(f"HTTP {response.status} from {url.partition('?')[0]}")
    return response
