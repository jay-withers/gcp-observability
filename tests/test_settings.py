"""Secret resolution."""

from __future__ import annotations

import pytest

from observability import settings


def test_an_optional_secret_that_is_not_set_is_none() -> None:
    assert settings.optional_secret("MCP-TOKEN") is None


def test_an_optional_secret_is_read_once(monkeypatch: pytest.MonkeyPatch) -> None:
    reads: list[str] = []

    def resolve_optional(name: str, *, project: str) -> str:
        reads.append(name)
        return "zz-token"

    monkeypatch.setattr(settings.secretmanager, "resolve_optional", resolve_optional)
    assert settings.optional_secret("MCP-TOKEN") == "zz-token"
    assert settings.optional_secret("MCP-TOKEN") == "zz-token"
    assert reads == ["MCP-TOKEN"]
