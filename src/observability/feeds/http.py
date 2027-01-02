"""One authenticated HTTPS call, and errors that never repeat what came back."""

from __future__ import annotations

import json
import urllib.error
import urllib.request
from collections.abc import Mapping
from dataclasses import dataclass
from http.client import HTTPException
from typing import Any, Protocol

TIMEOUT_SECONDS = 90


class FeedError(Exception):
    """Its message is printed in a public run log: a URL and a status, never a body."""


class Refused(FeedError):
    """One thing that will be refused however often it is asked for."""


class Troubles:
    """Errors met along the way, which fail the run only once it has done the rest.

    A refusal is only a warning: failing would repeat everything else for the sake of it.
    """

    def __init__(self) -> None:
        self._count = 0
        self._said: set[str] = set()

    def note(self, error: FeedError, repo: str) -> None:
        refused = isinstance(error, Refused)
        self._count += not refused
        print(f"::{'warning' if refused else 'error'}::{error} ({repo})")

    def warn_once(self, text: str) -> None:
        if text not in self._said:
            self._said.add(text)
            print(f"::warning::{text}")

    def settle(self) -> None:
        if self._count:
            raise FeedError("This run is incomplete, so the next one looks at the same time again.")


@dataclass(frozen=True)
class Response:
    status: int
    headers: Mapping[str, str]
    body: bytes

    def json(self) -> Any:
        return json.loads(self.body)


class _HttpsOnly(urllib.request.HTTPRedirectHandler):
    def redirect_request(
        self, req: urllib.request.Request, fp: Any, code: int, msg: str, headers: Any, newurl: str
    ) -> urllib.request.Request | None:
        if not newurl.startswith("https://"):
            fp.close()
            raise FeedError("refusing a redirect that isn't https")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


_opener = urllib.request.build_opener(_HttpsOnly)


class Fetch(Protocol):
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
    ) -> Response: ...


def _end(response: Any, most: int) -> bytes:
    kept = b""
    while chunk := response.read(most):
        kept = (kept + chunk)[-most:]
    return kept


def fetch(
    method: str,
    url: str,
    *,
    token: str,
    body: Any = None,
    accept: str | None = None,
    scheme: str = "Bearer",
    last: int = 0,
) -> Response:
    """A `body` of bytes is a Sentry envelope, sent as it is. Any other goes as JSON.

    `last` keeps only that many bytes from the end of the answer.
    """
    if not url.startswith("https://"):
        raise FeedError("refusing a URL that isn't https")
    raw = body is None or isinstance(body, bytes)
    data = body if raw else json.dumps(body).encode()
    request = urllib.request.Request(url, data=data, method=method)  # noqa: S310
    # Unredirected: GitHub's archive links redirect to a host that needs no token of ours.
    request.add_unredirected_header("Authorization", f"{scheme} {token}")
    if data is not None:
        kind = "application/x-sentry-envelope" if raw else "application/json"
        request.add_header("Content-Type", kind)
    if accept:
        request.add_header("Accept", accept)
    try:
        with _opener.open(request, timeout=TIMEOUT_SECONDS) as response:
            content = _end(response, last) if last else response.read()
            return Response(response.status, dict(response.headers), content)
    except urllib.error.HTTPError as exc:
        with exc:
            return Response(exc.code, dict(exc.headers), exc.read())
    except (OSError, HTTPException) as exc:
        raise FeedError(f"{type(exc).__name__} from {url.partition('?')[0]}") from None


def _later(response: Response) -> bool:
    """Whether the same call may work another time."""
    if response.status != 403:
        return response.status in (401, 429) or response.status >= 500
    headers = {name.lower(): value for name, value in response.headers.items()}
    return (
        "retry-after" in headers
        or headers.get("x-ratelimit-remaining") == "0"
        or b"rate limit" in response.body
    )


def expect(response: Response, url: str) -> Response:
    if response.status != 200:
        kind = FeedError if _later(response) else Refused
        raise kind(f"HTTP {response.status} from {url.partition('?')[0]}")
    return response
