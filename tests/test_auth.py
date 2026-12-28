"""The sign-in gate, and what is outside it."""

from __future__ import annotations

import pytest
from appkit import csrf
from fastapi.testclient import TestClient
from starlette.routing import Route

from observability.api import routes
from observability.api.main import create_app

from .conftest import PASSCODE, FakeSource, clear_caches

SIGN_IN = {"/login", "/login/google", "/login/google/callback"}
PUBLIC = SIGN_IN | {"/health", "/healthz", "/ready", "/readyz"}
# Behind its own token: tests/test_mcp.py.
BEARER = {"/mcp"}


def test_a_signed_out_visitor_is_sent_to_sign_in_from_every_other_route(
    anonymous: TestClient, source: FakeSource
) -> None:
    # Whatever is added to the app is either listed here as public or gated.
    direct = {r.path for r in anonymous.app.routes if isinstance(r, Route)}  # type: ignore[attr-defined]
    assert direct <= PUBLIC | BEARER
    assert {r.path for r in routes.public.routes} == SIGN_IN  # type: ignore[attr-defined]
    gated = [r.path for r in routes.router.routes]  # type: ignore[attr-defined]
    pages = {
        "/",
        "/apps/{repo}",
        "/apps/{repo}/{view}",
        "/deploys",
        "/jobs",
        "/errors",
        "/requests",
    }
    assert pages <= set(gated)
    for route in gated:
        for path in (
            route.format(repo="health", view="jobs"),
            route.format(repo="nope", view="nope"),
        ):
            response = anonymous.get(path, follow_redirects=False)
            assert (response.status_code, response.headers.get("location")) == (303, "/login"), path
    assert source.calls == []


def test_a_wrong_passcode_is_refused(anonymous: TestClient) -> None:
    token = csrf.token_in(anonymous.get("/login").text)
    response = anonymous.post("/login", data={"passcode": "nope", "csrf_token": token})
    assert response.status_code == 401
    assert "That passcode isn&#39;t right." in response.text
    assert anonymous.get("/", follow_redirects=False).status_code == 303


def test_a_login_without_the_form_token_never_tries_the_passcode(anonymous: TestClient) -> None:
    anonymous.get("/login")
    response = anonymous.post("/login", data={"passcode": PASSCODE, "csrf_token": "forged"})
    assert response.status_code == 403
    assert "expired" in response.text


def test_a_browser_that_keeps_no_cookie_is_told_so(anonymous: TestClient) -> None:
    response = anonymous.post("/login", data={"passcode": PASSCODE})
    assert response.status_code == 403
    assert "cookies" in response.text


@pytest.mark.parametrize("path", ["/health", "/healthz"])
def test_health_reports_the_tag(
    anonymous: TestClient, monkeypatch: pytest.MonkeyPatch, path: str
) -> None:
    monkeypatch.setenv("IMAGE_TAG", "v9.8.7")
    response = anonymous.get(path)
    assert response.status_code == 200
    assert response.json()["version"] == "v9.8.7"


@pytest.mark.parametrize("path", ["/ready", "/readyz"])
def test_ready_does_one_cheap_read(anonymous: TestClient, source: FakeSource, path: str) -> None:
    assert anonymous.get(path).status_code == 200
    assert source.calls == ["ping"]


def test_ready_fails_when_the_read_is_refused(anonymous: TestClient, source: FakeSource) -> None:
    source.refuse = {"ping"}
    assert anonymous.get("/ready").status_code == 503


def test_ready_cannot_be_used_to_spend_the_read_quota(
    anonymous: TestClient, source: FakeSource
) -> None:
    for _ in range(5):
        anonymous.get("/ready")
    assert source.calls == ["ping"]


def test_demo_data_on_cloud_run_is_not_ready(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("K_SERVICE", "observability")
    clear_caches()
    client = TestClient(create_app(), base_url="https://testserver")
    assert client.get("/ready").status_code == 503


def test_security_headers_are_on_every_page(client: TestClient) -> None:
    policy = client.get("/").headers["Content-Security-Policy"]
    assert "script-src 'self'" in policy
