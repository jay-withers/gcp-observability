"""Sign in with Google from the outside: who gets in, who doesn't, and what is said."""

from __future__ import annotations

import base64
import io
import json
import time
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qs, parse_qsl, urlencode, urlsplit

import pytest
from appkit import csrf, googlesignin
from fastapi.testclient import TestClient

from observability.api import deps
from observability.api.main import create_app
from observability.google import GoogleSource
from observability.model import ErrorLine, ErrorLog

from . import fake_google
from .conftest import PASSCODE, FakeSource, clear_caches, now, sign_in, stamp
from .fake_google import PERSON, config, start

BUTTON = "Sign in with Google"
CALLBACK = "/login/google/callback"


class Google:
    """The token endpoint, with an answer each test can change."""

    def __init__(self) -> None:
        self.claims: dict[str, Any] = {}
        self.drop: set[str] = set()
        self.error: Exception | None = None
        self.body: bytes | None = None
        self.calls = 0

    def urlopen(self, request: Any, timeout: float) -> io.BytesIO:
        self.calls += 1
        if self.error:
            raise self.error
        if self.body is not None:
            return io.BytesIO(self.body)
        form = dict(parse_qsl(request.data.decode()))
        claims = {
            "iss": "https://accounts.google.com",
            "aud": form["client_id"],
            "exp": int(time.time()) + 3600,
            "nonce": form["code"],
            "email": PERSON,
            "email_verified": True,
            **self.claims,
        }
        claims = {k: v for k, v in claims.items() if k not in self.drop}
        body = base64.urlsafe_b64encode(json.dumps(claims).encode()).decode().rstrip("=")
        return io.BytesIO(json.dumps({"id_token": f"h.{body}.s"}).encode())


@pytest.fixture
def google(monkeypatch: pytest.MonkeyPatch) -> Google:
    fake = Google()
    fake_google.set_up(monkeypatch, config(PERSON))
    monkeypatch.setattr(googlesignin, "urlopen", fake.urlopen)
    return fake


def signed_in(client: TestClient) -> bool:
    return client.get("/", follow_redirects=False).status_code == 200


def refused(client: TestClient, url: str) -> str:
    """The callback's page, once it is a plain 403 sign-in page that signed nobody in."""
    response = client.get(url, follow_redirects=False)
    assert response.status_code == 403, response.text
    assert response.headers["content-type"].startswith("text/html")
    assert 'name="passcode"' in response.text
    for value in (v for k, v in parse_qsl(urlsplit(url).query) if k in {"code", "state"}):
        assert value not in response.text
    assert "Traceback" not in response.text
    assert not signed_in(client)
    return response.text


# --- the sign-in page ---


def test_the_button_comes_before_the_passcode(anonymous: TestClient, google: Google) -> None:
    text = anonymous.get("/login").text
    assert 0 < text.index(BUTTON) < text.index('name="passcode"')


def test_the_passcode_still_works_beside_google(anonymous: TestClient, google: Google) -> None:
    assert signed_in(sign_in(anonymous))
    assert google.calls == 0


@pytest.mark.parametrize(
    "raw",
    [
        "",
        " ",
        "{",
        "null",
        "[]",
        '"text"',
        "{}",
        '{"client_id": "a", "client_secret": "b"}',
        '{"client_id": "a", "client_secret": "b", "allowed_emails": null}',
        '{"client_id": "a", "client_secret": "b", "allowed_emails": "pat@example.com"}',
        '{"client_id": "a", "client_secret": "b", "allowed_emails": [1]}',
        '{"client_id": "", "client_secret": "b", "allowed_emails": ["pat@example.com"]}',
        '{"client_id": "a", "client_secret": "", "allowed_emails": ["pat@example.com"]}',
        '{"client_id": 5, "client_secret": "b", "allowed_emails": ["pat@example.com"]}',
        '{"client_id": "a", "allowed_emails": ["pat@example.com"]}',
    ],
)
def test_a_malformed_setting_leaves_the_passcode_working(
    monkeypatch: pytest.MonkeyPatch, anonymous: TestClient, raw: str
) -> None:
    fake_google.set_up(monkeypatch, raw)
    page = anonymous.get("/login")
    assert page.status_code == 200
    assert BUTTON not in page.text
    for path in ("/login/google", f"{CALLBACK}?code=c&state=s"):
        assert anonymous.get(path, follow_redirects=False).status_code < 500, path
    assert signed_in(sign_in(anonymous))


@pytest.mark.parametrize("base", ["", "not a url", "observability.example.com", "/"])
def test_a_bad_base_url_leaves_the_passcode_working(
    monkeypatch: pytest.MonkeyPatch, anonymous: TestClient, base: str
) -> None:
    fake_google.set_up(monkeypatch, config(PERSON), base)
    page = anonymous.get("/login")
    assert page.status_code == 200
    assert BUTTON not in page.text
    assert signed_in(sign_in(anonymous))


def test_a_base_url_with_a_trailing_slash_still_works(
    monkeypatch: pytest.MonkeyPatch, anonymous: TestClient
) -> None:
    fake_google.set_up(monkeypatch, config(PERSON), "https://testserver/")
    url = start(anonymous)
    assert urlsplit(url).path == CALLBACK
    anonymous.get(url, follow_redirects=False)
    assert signed_in(anonymous)


# --- getting in ---


def test_someone_listed_lands_on_the_overview(anonymous: TestClient, google: Google) -> None:
    response = anonymous.get(start(anonymous), follow_redirects=False)
    assert response.status_code in (302, 303)
    assert urlsplit(response.headers["location"]).path == "/"
    assert signed_in(anonymous)


def test_google_is_asked_for_only_the_email_address(anonymous: TestClient, google: Google) -> None:
    location = anonymous.get("/login/google", follow_redirects=False).headers["location"]
    url = urlsplit(location)
    assert (url.scheme, url.hostname) == ("https", "accounts.google.com")
    asked = parse_qs(url.query)
    assert set(asked["scope"][0].split()) == {"openid", "email"}
    assert "the-client-secret" not in location


def test_the_list_ignores_case_and_spaces(
    monkeypatch: pytest.MonkeyPatch, anonymous: TestClient, google: Google
) -> None:
    monkeypatch.setenv("GOOGLE_SIGN_IN", config("  Pat@Example.COM "))
    clear_caches()
    google.claims["email"] = "PAT@example.com"
    anonymous.get(start(anonymous), follow_redirects=False)
    assert signed_in(anonymous)


def test_the_session_cookie_is_kept_from_scripts_and_http(
    anonymous: TestClient, google: Google
) -> None:
    response = anonymous.get(start(anonymous), follow_redirects=False)
    cookies = [c.lower() for c in response.headers.get_list("set-cookie")]
    assert cookies
    for cookie in cookies:
        assert "httponly" in cookie
        assert "secure" in cookie
        assert "samesite" in cookie


# --- not getting in ---


@pytest.mark.parametrize(
    "claims",
    [
        {"email": "sam@example.com"},
        {"email": "pat@example.com.evil.test"},
        {"email": "xpat@example.com"},
        {"email": "p\u0430t@example.com"},
        {"email": ""},
        {"email": None},
        {"email": ["pat@example.com"]},
        {"email_verified": False},
        {"email_verified": "false"},
        {"email_verified": None},
        {"aud": "someone-else"},
        {"iss": "https://evil.test"},
        {"exp": 1},
        {"exp": "soon"},
        {"nonce": "another"},
    ],
    ids=str,
)
def test_a_wrong_account_or_token_is_refused(
    anonymous: TestClient, google: Google, claims: dict[str, Any]
) -> None:
    google.claims = claims
    refused(anonymous, start(anonymous))


@pytest.mark.parametrize("claim", ["email", "email_verified", "aud", "iss", "exp", "nonce"])
def test_a_token_missing_a_claim_is_refused(
    anonymous: TestClient, google: Google, claim: str
) -> None:
    google.drop = {claim}
    refused(anonymous, start(anonymous))


@pytest.mark.parametrize(
    "error",
    [
        URLError("no route"),
        TimeoutError(),
        ConnectionResetError(),
        HTTPError("https://oauth2.googleapis.com/token", 400, "Bad", {}, io.BytesIO(b"{}")),  # type: ignore[arg-type]
    ],
    ids=lambda e: type(e).__name__,
)
def test_a_token_endpoint_that_fails_is_refused(
    anonymous: TestClient, google: Google, error: Exception
) -> None:
    google.error = error
    refused(anonymous, start(anonymous))


@pytest.mark.parametrize(
    "body",
    [b"", b"<html>", b"null", b"[]", b"{}", b'{"id_token": 5}', b'{"id_token": "a.b"}', b"\xff"],
)
def test_a_token_answer_that_is_rubbish_is_refused(
    anonymous: TestClient, google: Google, body: bytes
) -> None:
    google.body = body
    refused(anonymous, start(anonymous))


def test_cancelling_at_google_is_refused_plainly(anonymous: TestClient, google: Google) -> None:
    state = parse_qs(urlsplit(start(anonymous)).query)["state"][0]
    text = refused(anonymous, f"{CALLBACK}?{urlencode({'error': 'access_denied', 'state': state})}")
    assert "access_denied" not in text
    assert google.calls == 0


@pytest.mark.parametrize(
    "query",
    [
        "",
        "code=SECRETCODE",
        "state=SECRETSTATE",
        "code=SECRETCODE&state=SECRETSTATE",
        "code=&state=",
        "code=SECRETCODE&code=OTHERCODE&state=SECRETSTATE",
        "error=%3Cscript%3Ealert(1)%3C/script%3E",
        "code=%00%ff&state=%F0%9F%98%80",
        "code=" + "A" * 5000 + "&state=" + "B" * 5000,
    ],
)
def test_a_callback_nobody_started_is_refused(
    anonymous: TestClient, google: Google, query: str
) -> None:
    text = refused(anonymous, f"{CALLBACK}?{query}")
    assert "<script>alert" not in text
    assert google.calls == 0


def test_a_callback_works_only_in_the_browser_that_started_it(
    source: FakeSource, google: Google
) -> None:
    app = create_app(source)
    mine = TestClient(app, base_url="https://testserver")
    theirs = TestClient(app, base_url="https://testserver")
    url = start(mine)
    start(theirs)
    refused(theirs, url)
    assert google.calls == 0


def test_a_callback_works_once(anonymous: TestClient, google: Google) -> None:
    url = start(anonymous)
    anonymous.get(url, follow_redirects=False)
    assert signed_in(anonymous)
    del anonymous.cookies[deps.COOKIE_NAME]
    assert anonymous.get(url, follow_redirects=False).status_code == 403


def test_a_sign_in_left_too_long_is_refused(
    monkeypatch: pytest.MonkeyPatch, anonymous: TestClient, google: Google
) -> None:
    url = start(anonymous)
    real = time.time
    monkeypatch.setattr(time, "time", lambda: real() + 3600)
    refused(anonymous, url)


def test_the_passcode_works_after_a_refusal(anonymous: TestClient, google: Google) -> None:
    google.claims["email"] = "sam@example.com"
    text = refused(anonymous, start(anonymous))
    assert BUTTON in text
    response = anonymous.post(
        "/login",
        data={"passcode": PASSCODE, "csrf_token": csrf.token_in(text)},
        follow_redirects=False,
    )
    assert response.status_code == 303
    assert signed_in(anonymous)


def test_an_empty_list_lets_nobody_in_by_google(
    monkeypatch: pytest.MonkeyPatch, anonymous: TestClient, google: Google
) -> None:
    monkeypatch.setenv("GOOGLE_SIGN_IN", config())
    clear_caches()
    for email in (PERSON, ""):
        google.claims["email"] = email
        refused(anonymous, start(anonymous))
    assert signed_in(sign_in(anonymous))


# --- afterwards ---


def restart(client: TestClient, source: FakeSource) -> TestClient:
    clear_caches()
    fresh = TestClient(create_app(source), base_url="https://testserver")
    fresh.cookies.update(client.cookies)
    return fresh


def test_taking_someone_off_the_list_ends_their_session(
    monkeypatch: pytest.MonkeyPatch, anonymous: TestClient, source: FakeSource, google: Google
) -> None:
    anonymous.get(start(anonymous), follow_redirects=False)
    assert signed_in(restart(anonymous, source))
    monkeypatch.setenv("GOOGLE_SIGN_IN", config("sam@example.com"))
    assert not signed_in(restart(anonymous, source))


@pytest.mark.parametrize("raw", ["", "{"])
def test_turning_google_off_ends_its_sessions_but_not_the_passcodes(
    monkeypatch: pytest.MonkeyPatch, source: FakeSource, google: Google, raw: str
) -> None:
    app = create_app(source)
    by_google = TestClient(app, base_url="https://testserver")
    by_google.get(start(by_google), follow_redirects=False)
    by_passcode = sign_in(TestClient(app, base_url="https://testserver"))
    monkeypatch.setenv("GOOGLE_SIGN_IN", raw)
    assert not signed_in(restart(by_google, source))
    assert signed_in(restart(by_passcode, source))


def test_adding_someone_keeps_everyone_else_signed_in(
    monkeypatch: pytest.MonkeyPatch, anonymous: TestClient, source: FakeSource, google: Google
) -> None:
    anonymous.get(start(anonymous), follow_redirects=False)
    monkeypatch.setenv("GOOGLE_SIGN_IN", config("sam@example.com", PERSON))
    assert signed_in(restart(anonymous, source))


@pytest.mark.parametrize("token", [None, "test-mcp-token"])
def test_a_google_session_does_not_open_mcp(
    monkeypatch: pytest.MonkeyPatch, anonymous: TestClient, google: Google, token: str | None
) -> None:
    if token:
        monkeypatch.setenv("MCP_TOKEN", token)
        clear_caches()
    before = anonymous.post("/mcp", json={}).status_code
    anonymous.get(start(anonymous), follow_redirects=False)
    assert signed_in(anonymous)
    assert anonymous.post("/mcp", json={}).status_code == before == (401 if token else 404)


# --- the callback's address in the logs ---

SECRETS = ("STATEVALUE", "4/0CODEVALUE")
URL = f"https://health.example.com{CALLBACK}?state={SECRETS[0]}&code={SECRETS[1]}&scope=email"
ENTRIES: dict[str, dict[str, Any]] = {
    "request": {"httpRequest": {"requestMethod": "GET", "requestUrl": URL, "status": 500}},
    "text": {"textPayload": f"unhandled error on GET {URL}"},
    "message": {"jsonPayload": {"message": f"unhandled error on GET {URL}"}},
    "field": {"jsonPayload": {"url": URL}},
}


def logged(entry: dict[str, Any]) -> ErrorLog:
    """`entry` as the app reads it from Cloud Logging."""

    class Answer:
        status_code = 200

        def json(self) -> dict[str, Any]:
            labels = {"project_id": "jaywithers-health-dev", "service_name": "health"}
            resource = {"type": "cloud_run_revision", "labels": labels}
            return {"entries": [{"timestamp": stamp(hours=1), "resource": resource, **entry}]}

    class Session:
        def request(self, method: str, url: str, **kwargs: Any) -> Answer:
            return Answer()

    google = GoogleSource(Session, project="p", region="r", environment="dev")
    return google.errors(now(), None)


@pytest.fixture(params=ENTRIES)
def failed_callback(
    request: pytest.FixtureRequest, source: FakeSource, monkeypatch: pytest.MonkeyPatch
) -> ErrorLine:
    log = logged(ENTRIES[request.param])
    monkeypatch.setattr(source, "errors", lambda since, project: log)
    return log.lines[0]


@pytest.mark.parametrize("path", ["/errors", "/apps/health/errors"])
def test_the_errors_pages_never_show_googles_code_or_state(
    client: TestClient, failed_callback: ErrorLine, path: str
) -> None:
    response = client.get(path)
    assert response.status_code == 200
    assert 'class="sample"' in response.text
    assert [s for s in SECRETS if s in response.text] == []


def test_mcp_never_sends_googles_code_or_state(
    source: FakeSource, failed_callback: ErrorLine, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("MCP_TOKEN", "test-mcp-token")
    clear_caches()
    with TestClient(create_app(source), base_url="https://testserver") as server:
        response = server.post(
            "/mcp",
            json={
                "jsonrpc": "2.0",
                "id": 1,
                "method": "tools/call",
                "params": {"name": "errors", "arguments": {}},
            },
            headers={
                "Accept": "application/json, text/event-stream",
                "Authorization": "Bearer test-mcp-token",
            },
        )
    assert response.status_code == 200
    assert "jaywithers-health-dev" in response.text
    assert [s for s in SECRETS if s in response.text] == []
