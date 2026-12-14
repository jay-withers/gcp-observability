"""Where the pages' data comes from."""

from __future__ import annotations

import threading
import time
from collections.abc import Callable
from concurrent.futures import Future
from datetime import datetime
from typing import Any, Protocol, TypeVar

from .model import DeployLog, ErrorLog, FeedRun, OpsLog, Revision, Run, Traffic
from .settings import App

T = TypeVar("T")

FAILURE_TTL_SECONDS = 30


class Refused(Exception):
    """An API answered with something other than success."""


class Source(Protocol):
    def deploys(self, since: datetime) -> DeployLog: ...

    def revisions(self, app: App) -> list[Revision]: ...

    def runs(self, app: App) -> list[Run]: ...

    def errors(self, since: datetime, project: str | None) -> ErrorLog: ...

    def errors_outside(self, since: datetime, projects: tuple[str, ...]) -> ErrorLog: ...

    def feed(self, name: str, since: datetime) -> FeedRun: ...

    def ops(self, since: datetime) -> OpsLog: ...

    def requests(self, app: App, since: datetime) -> Traffic: ...

    def ping(self) -> None: ...


class Cached:
    """Makes one call per read at a time and reuses it, a failure only briefly."""

    def __init__(
        self, source: Source, ttl: float, clock: Callable[[], float] = time.monotonic
    ) -> None:
        self._source = source
        self._ttl = ttl
        self._clock = clock
        self._entries: dict[tuple[Any, ...], tuple[float, Future[Any]]] = {}
        self._lock = threading.Lock()

    def _read(self, read: Callable[..., T], *args: Any) -> T:
        key = (read.__name__, *args)
        with self._lock:
            expired = [k for k, (until, _) in self._entries.items() if until <= self._clock()]
            for old in expired:
                del self._entries[old]
            if entry := self._entries.get(key):
                future = entry[1]
            else:
                future = Future()
                self._entries[key] = (float("inf"), future)
        if not entry:
            try:
                value = read(*args)
            except BaseException as exc:
                self._expire(key, future, min(self._ttl, FAILURE_TTL_SECONDS))
                future.set_exception(exc)
            else:
                self._expire(key, future, self._ttl)
                future.set_result(value)
        result: T = future.result()
        return result

    def _expire(self, key: tuple[Any, ...], future: Future[Any], ttl: float) -> None:
        with self._lock:
            self._entries[key] = (self._clock() + ttl, future)

    def deploys(self, since: datetime) -> DeployLog:
        return self._read(self._source.deploys, since)

    def revisions(self, app: App) -> list[Revision]:
        return self._read(self._source.revisions, app)

    def runs(self, app: App) -> list[Run]:
        return self._read(self._source.runs, app)

    def errors(self, since: datetime, project: str | None) -> ErrorLog:
        return self._read(self._source.errors, since, project)

    def errors_outside(self, since: datetime, projects: tuple[str, ...]) -> ErrorLog:
        return self._read(self._source.errors_outside, since, projects)

    def feed(self, name: str, since: datetime) -> FeedRun:
        return self._read(self._source.feed, name, since)

    def ops(self, since: datetime) -> OpsLog:
        return self._read(self._source.ops, since)

    def requests(self, app: App, since: datetime) -> Traffic:
        return self._read(self._source.requests, app, since)

    def ping(self) -> None:
        self._read(self._source.ping)
