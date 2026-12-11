"""Where the pages' data comes from."""

from __future__ import annotations

import threading
import time
from collections.abc import Callable
from datetime import datetime
from typing import Any, Protocol, TypeVar

from .model import ErrorLog, Revision, Run, Traffic
from .settings import App

T = TypeVar("T")


class Refused(Exception):
    """An API answered with something other than success."""


class Source(Protocol):
    def deploys(self, since: datetime) -> list[dict[str, Any]]: ...

    def revisions(self, app: App) -> list[Revision]: ...

    def runs(self, app: App) -> list[Run]: ...

    def errors(self, since: datetime, project: str | None) -> ErrorLog: ...

    def requests(self, app: App, since: datetime) -> Traffic: ...

    def ping(self) -> None: ...


class Cached:
    """Reuses successful reads for `ttl` seconds."""

    def __init__(
        self, source: Source, ttl: float, clock: Callable[[], float] = time.monotonic
    ) -> None:
        self._source = source
        self._ttl = ttl
        self._clock = clock
        self._entries: dict[tuple[Any, ...], tuple[float, Any]] = {}
        self._lock = threading.Lock()

    def _read(self, read: Callable[..., T], *args: Any) -> T:
        key = (read.__name__, *args)
        with self._lock:
            expired = [k for k, (until, _) in self._entries.items() if until <= self._clock()]
            for old in expired:
                del self._entries[old]
            if key in self._entries:
                return self._entries[key][1]
        value = read(*args)
        with self._lock:
            self._entries[key] = (self._clock() + self._ttl, value)
        return value

    def deploys(self, since: datetime) -> list[dict[str, Any]]:
        return self._read(self._source.deploys, since)

    def revisions(self, app: App) -> list[Revision]:
        return self._read(self._source.revisions, app)

    def runs(self, app: App) -> list[Run]:
        return self._read(self._source.runs, app)

    def errors(self, since: datetime, project: str | None) -> ErrorLog:
        return self._read(self._source.errors, since, project)

    def requests(self, app: App, since: datetime) -> Traffic:
        return self._read(self._source.requests, app, since)

    def ping(self) -> None:
        self._read(self._source.ping)
