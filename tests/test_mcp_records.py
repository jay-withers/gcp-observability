"""What /mcp sends of each record: every field by name, or held back on purpose."""

from __future__ import annotations

import importlib
import inspect
import pkgutil
from dataclasses import fields, is_dataclass

import pytest
from fastapi.testclient import TestClient
from pydantic import BaseModel
from pydantic_settings import BaseSettings

import observability
from observability.api.main import create_app
from observability.api.mcp import SENT
from observability.costs import Bar, Cost
from observability.delivery import Change, Repair, Repairs, RepoShipped, Shipped
from observability.model import DeployLog, ErrorLine, ErrorLog, FeedRun, OpsLog, Traffic
from observability.security import Finding, RepoSecurity
from observability.settings import App

from .conftest import PASSCODE, FakeSource, clear_caches
from .test_mcp import INITIALIZE, REQUIRED, TOKEN, TOOLS, call, rpc

_RAW = "sent only as the Errors page groups them, by kind"
_BILLING = "billing rows, sent only as the Costs page sums them"

# Fields `record` never sends, and what becomes of each instead.
WITHHELD: dict[tuple[type, str], str] = {
    (App, "request_metric"): "which metric the figures are read from",
    (DeployLog, "rows"): "raw payloads: only those `deploys.trusted` believes go out, as deploys",
    (DeployLog, "truncated"): "sent as `older_unread`",
    (ErrorLog, "lines"): _RAW,
    (ErrorLog, "truncated"): "sent as `older_unread`",
    (ErrorLine, "when"): _RAW,
    (ErrorLine, "project"): _RAW,
    (ErrorLine, "workload"): _RAW,
    # Anyone can get text into a log line: a request path, an address, a user agent.
    (ErrorLine, "message"): f"{_RAW}, with addresses and user agents masked",
    (OpsLog, "rows"): "raw payloads, sent only as `feed_checks` reads them",
    (OpsLog, "truncated"): "sent as `older_unread`",
    (Traffic, "days"): "sent as the SLO figures' daily counts",
    (Traffic, "latency"): "raw buckets, sent as p95 and the latency SLI",
    (FeedRun, "rows"): "raw feed rows, sent only as the pages read them",
    **{(Cost, f.name): _BILLING for f in fields(Cost)},
    (Bar, "width"): "how long the page draws the bar",
    (Finding, "url"): "a row's text: only a GitHub address goes out, as `link`",
    (Change, "url"): "a row's text: only a GitHub address goes out, as `link`",
    (Repair, "url"): "the page doesn't link it; a failed deploy's run is in `deploys`",
    (RepoSecurity, "open"): "sent as the paged `to_act_on` and `waiting_upstream`",
    (RepoSecurity, "waivers"): "sent as the paged `waivers`",
    (RepoShipped, "changes"): "sent as the paged `changes`, each with its repo",
    (Shipped, "repos"): "sent as `repos` and the paged `changes`",
    (Repairs, "fixed"): "sent as the paged `deploys_fixed` and `vulnerabilities_fixed`",
    (Repairs, "open"): "sent as the paged `deploys_open`",
    (Repairs, "typical"): "sent as `deploys_typical` and `vulnerabilities_typical`, in words",
    (Repairs, "buckets"): "the page's chart",
}


def names(kind: type) -> set[str]:
    if is_dataclass(kind):
        return {f.name for f in fields(kind)}
    assert issubclass(kind, BaseModel)
    return set(kind.model_fields)


def record_types() -> set[type]:
    """Every dataclass and model in the app. The feeds only write, and settings aren't records."""
    found: set[type] = set()
    for module in pkgutil.walk_packages(observability.__path__, "observability."):
        if module.name.startswith("observability.feeds"):
            continue
        for _, kind in inspect.getmembers(importlib.import_module(module.name), inspect.isclass):
            if kind.__module__ != module.name:
                continue
            if is_dataclass(kind) or (
                issubclass(kind, BaseModel) and not issubclass(kind, BaseSettings)
            ):
                found.add(kind)
    return found


def test_every_field_of_every_record_is_sent_or_withheld() -> None:
    kinds = record_types()
    assert len(kinds) > 20
    for kind in kinds:
        unsaid = {
            n for n in names(kind) if n not in SENT.get(kind, ()) and (kind, n) not in WITHHELD
        }
        assert not unsaid, f"{kind.__name__}: list {sorted(unsaid)} in SENT or WITHHELD"


def test_every_name_sent_or_withheld_is_one_the_record_has() -> None:
    for kind, sent in SENT.items():
        for name in sent:
            assert (kind, name) not in WITHHELD, name
            assert name in names(kind) or isinstance(getattr(kind, name, None), property), name
    for kind, name in WITHHELD:
        assert name in names(kind), name


def test_no_secret_the_passcode_or_the_token_is_ever_sent(
    source: FakeSource, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("MCP_TOKEN", TOKEN)
    monkeypatch.setenv("COOKIE_SECRET", "zz-cookie-secret")
    clear_caches()
    with TestClient(create_app(source), base_url="https://testserver") as client:
        said = [call(client, tool, **REQUIRED.get(tool, {}))[1] for tool in sorted(TOOLS)]
        said += [rpc(client, "initialize", INITIALIZE).text, rpc(client, "tools/list").text]
    for text in said:
        for secret in (TOKEN, PASSCODE, "zz-cookie-secret"):
            assert secret not in text
