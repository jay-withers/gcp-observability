"""Sending to Sentry. Its errors never say where to, as the address is half of a secret."""

from __future__ import annotations

import json
import re
from datetime import datetime
from typing import Any
from urllib.parse import quote

from .. import times
from .http import FeedError, Fetch, Refused, Response

RELEASES = "https://de.sentry.io/api/0/organizations/jaywithers/releases/"
SHORT_SECONDS = 3600
_DSN = re.compile(r"https://(?P<key>\w+)@(?P<host>[\w.-]+)/(?P<project>\d+)")


class Unavailable(FeedError):
    """Sentry is taking nothing for now, so there is no point in trying the next one."""


class Limited(Unavailable):
    """Over a limit that will outlast the next few runs, such as the month's allowance."""


def _long(response: Response) -> bool:
    headers = {name.lower(): value for name, value in response.headers.items()}
    wait = headers.get("retry-after", "")
    return wait.isdecimal() and int(wait) > SHORT_SECONDS


def _call(
    fetch: Fetch, method: str, url: str, refusals: tuple[int, ...], **options: Any
) -> Response:
    """`refusals` are the answers that are about this one thing."""
    try:
        response = fetch(method, url, **options)
    except FeedError:
        raise Unavailable("no answer from Sentry") from None
    if response.status in (200, 201, 208):
        return response
    if response.status in refusals:
        raise Refused(f"HTTP {response.status} from Sentry")
    kind = Limited if response.status == 429 and _long(response) else Unavailable
    raise kind(f"HTTP {response.status} from Sentry")


class Events:
    """One project's errors, by its DSN."""

    def __init__(self, fetch: Fetch, dsn: str) -> None:
        self._fetch = fetch
        found = _DSN.fullmatch(dsn.strip())
        if not found:
            raise FeedError("SENTRY_GITHUB_DSN isn't a Sentry DSN")
        self._key = found["key"]
        self._url = f"https://{found['host']}/api/{found['project']}/envelope/"

    def send(self, event: dict[str, Any]) -> None:
        payload = json.dumps(event, ensure_ascii=False)
        header = {"type": "event", "length": len(payload.encode())}
        envelope = "\n".join(
            (json.dumps({"event_id": event["event_id"]}), json.dumps(header), payload, "")
        )
        _call(
            self._fetch,
            "POST",
            self._url,
            (400, 413),
            token=f"sentry_version=7, sentry_client=gcp-observability/1, sentry_key={self._key}",
            scheme="Sentry",
            body=envelope.encode(),
        )


class Releases:
    """The organization's releases, by a token that can do nothing else."""

    def __init__(self, fetch: Fetch, token: str) -> None:
        self._fetch = fetch
        self._token = token

    def _call(self, method: str, url: str, body: dict[str, Any] | None = None) -> Response:
        return _call(self._fetch, method, url, (400, 404, 413), token=self._token, body=body)

    def record(self, project: str, version: str, deploy: dict[str, str]) -> None:
        """Add `deploy` to the project's release, unless it has it. Sentry would add a repeat.

        Sentry lists only the last deploy of each release, so they must come oldest first.
        """
        self._call("POST", RELEASES, {"version": version, "projects": [project]})
        url = f"{RELEASES}{quote(version, safe='')}/deploys/"
        finished = datetime.fromisoformat(deploy["dateFinished"])
        for known in self._call("GET", url).json():
            last = times.parse(known["dateFinished"])
            if known["environment"] == deploy["environment"] and last and last >= finished:
                return
        self._call("POST", url, {**deploy, "projects": [project]})
