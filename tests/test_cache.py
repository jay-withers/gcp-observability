"""Reads are reused for a short while: Cloud Logging allows 60 a minute."""

from __future__ import annotations

import threading

import pytest

from observability.sources import Cached, Refused

from .conftest import FakeSource, now


def test_a_read_is_reused_until_it_expires() -> None:
    inner, clock = FakeSource(), [0.0]
    cached = Cached(inner, ttl=60, clock=lambda: clock[0])
    since = now()
    cached.deploys(since)
    cached.deploys(since)
    assert inner.calls == ["deploys"]
    clock[0] = 61
    cached.deploys(since)
    assert inner.calls == ["deploys", "deploys"]


def test_a_refusal_is_remembered_only_briefly() -> None:
    inner, clock = FakeSource(), [0.0]
    cached = Cached(inner, ttl=600, clock=lambda: clock[0])
    inner.refuse = {"ping"}
    for _ in range(3):
        with pytest.raises(Refused):
            cached.ping()
    assert inner.calls == ["ping"]
    inner.refuse = set()
    clock[0] = 31
    cached.ping()
    assert inner.calls == ["ping", "ping"]


def test_reads_arriving_together_make_one_call() -> None:
    entered, again, release = threading.Event(), threading.Event(), threading.Event()
    inner = FakeSource()

    def slow() -> None:
        (again if entered.is_set() else entered).set()
        release.wait(5)

    inner.ping = slow  # type: ignore[method-assign]
    slow.__name__ = "ping"
    cached = Cached(inner, ttl=60)
    first, second = threading.Thread(target=cached.ping), threading.Thread(target=cached.ping)
    first.start()
    assert entered.wait(5)
    second.start()
    called_twice = again.wait(0.3)
    release.set()
    first.join(5)
    second.join(5)
    assert not called_twice
