"""Reads are reused for a short while: Cloud Logging allows 60 a minute."""

from __future__ import annotations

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


def test_a_refusal_is_not_remembered() -> None:
    inner = FakeSource()
    cached = Cached(inner, ttl=60)
    inner.refuse = {"ping"}
    with pytest.raises(Refused):
        cached.ping()
    inner.refuse = set()
    cached.ping()
    assert inner.calls == ["ping", "ping"]
