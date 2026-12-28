"""Signing in with Google, beside the passcode. appkit tests the flow itself."""

from __future__ import annotations

import re
from urllib.error import URLError

import pytest
from appkit import csrf, googlesignin
from fastapi.testclient import TestClient

from observability import settings as settings_module
from observability.api.main import create_app

from . import fake_google
from .conftest import FakeSource, sign_in
from .fake_google import BASE_URL, set_up, start

BUTTON = f'href="{BASE_URL}/login/google"'


@pytest.fixture
def allowed(monkeypatch: pytest.MonkeyPatch) -> None:
    set_up(monkeypatch, fake_google.config(fake_google.PERSON))


@pytest.mark.usefixtures("allowed")
def test_the_google_button_comes_before_the_passcode(anonymous: TestClient) -> None:
    page = anonymous.get("/login").text
    assert page.index(BUTTON) < page.index('name="passcode"')
    assert "autofocus" not in page


def test_a_trailing_slash_on_the_base_url_is_not_doubled(
    anonymous: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    set_up(monkeypatch, fake_google.config(), f"{BASE_URL}/")
    assert BUTTON in anonymous.get("/login").text


@pytest.mark.usefixtures("allowed")
def test_the_button_starts_on_the_base_urls_host(source: FakeSource) -> None:
    """The run.app address answers too, but its cookies never reach the callback."""
    client = TestClient(create_app(source), base_url="https://observability-abc.a.run.app")
    assert BUTTON in client.get("/login").text


@pytest.mark.usefixtures("allowed")
def test_someone_on_the_list_lands_on_the_overview_signed_in(anonymous: TestClient) -> None:
    response = anonymous.get(start(anonymous), follow_redirects=False)
    assert (response.status_code, response.headers["location"]) == (303, "/")
    assert anonymous.get("/", follow_redirects=False).status_code == 200


@pytest.mark.usefixtures("allowed")
def test_the_passcode_still_works_beside_google(anonymous: TestClient) -> None:
    assert sign_in(anonymous).get("/", follow_redirects=False).status_code == 200


@pytest.mark.parametrize(
    ("config", "base_url"),
    [("", BASE_URL), ("not json", BASE_URL), (fake_google.config(fake_google.PERSON), "")],
    ids=["not set up", "malformed", "no base URL"],
)
def test_without_google_the_page_is_only_the_passcode(
    anonymous: TestClient, monkeypatch: pytest.MonkeyPatch, config: str, base_url: str
) -> None:
    set_up(monkeypatch, config, base_url)
    page = anonymous.get("/login")
    assert page.status_code == 200
    assert "google" not in page.text.lower()
    assert "autofocus" in page.text
    assert sign_in(anonymous).get("/", follow_redirects=False).status_code == 200


def test_a_secret_that_cannot_be_read_leaves_the_passcode(
    anonymous: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    set_up(monkeypatch, "")

    def refuse(name: str, *, project: str) -> str:
        raise RuntimeError("403")

    monkeypatch.setattr(settings_module.secretmanager, "resolve_optional", refuse)
    page = anonymous.get("/login")
    assert page.status_code == 200
    assert "google" not in page.text.lower()
    assert sign_in(anonymous).get("/", follow_redirects=False).status_code == 200


@pytest.mark.usefixtures("allowed")
def test_a_wrong_passcode_is_named_and_its_box_is_ready_again(anonymous: TestClient) -> None:
    token = csrf.token_in(anonymous.get("/login").text)
    page = anonymous.post("/login", data={"passcode": "nope", "csrf_token": token})
    assert page.status_code == 401
    assert "That passcode isn&#39;t right." in page.text
    assert BUTTON in page.text and "autofocus" in page.text


@pytest.mark.parametrize(
    "base_url",
    ["ftp://host", "https://", "https:///x", "https://host/path", "https://host?x", "https://a b"],
)
def test_a_base_url_that_is_not_an_origin_hides_the_button(
    anonymous: TestClient, monkeypatch: pytest.MonkeyPatch, base_url: str
) -> None:
    set_up(monkeypatch, fake_google.config(fake_google.PERSON), base_url)
    assert "google" not in anonymous.get("/login").text.lower()


def refused(client: TestClient, url: str, message: str) -> None:
    page = client.get(url, follow_redirects=False)
    assert page.status_code == 403
    said = re.search(r'<p class="error" role="alert">(.*?)</p>', page.text)
    assert said and message in said.group(1)
    # The way in is still there, and what Google sent isn't.
    assert BUTTON in page.text and 'name="passcode"' in page.text
    assert "autofocus" not in page.text
    assert "state=" not in page.text and "code=" not in page.text
    assert client.get("/", follow_redirects=False).status_code == 303


def test_an_account_that_is_not_on_the_list_is_told_so(
    anonymous: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    set_up(monkeypatch, fake_google.config("sam@example.com"))
    refused(anonymous, start(anonymous), "account isn")


@pytest.mark.usefixtures("allowed")
def test_a_cancelled_sign_in_says_so(anonymous: TestClient) -> None:
    refused(anonymous, f"{start(anonymous)}&error=access_denied", "cancelled")


@pytest.mark.usefixtures("allowed")
def test_an_expired_sign_in_says_so(anonymous: TestClient) -> None:
    refused(anonymous, "/login/google/callback?state=old&code=old", "expired")


@pytest.mark.usefixtures("allowed")
def test_a_failed_sign_in_says_so(anonymous: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    def unreachable(request: object, timeout: float) -> None:
        raise URLError("no route")

    monkeypatch.setattr(googlesignin, "urlopen", unreachable)
    refused(anonymous, start(anonymous), "didn")
