"""The real app on a free port, serving demo data, driven by Chromium."""

from __future__ import annotations

import os
import subprocess
import sys
from collections.abc import Iterator
from pathlib import Path

import pytest
from appkit import testing
from playwright.sync_api import BrowserType, Page

PASSCODE = "e2e-passcode"
ROOT = Path(__file__).resolve().parents[2]
LIBRARY = ROOT / "vendor" / "echarts.min.js"
ENV = {
    "VENDOR_DIR": str(LIBRARY.parent),
    "APP_PASSCODE": PASSCODE,
    "DEMO": "true",
    # Empty, not removed, or a developer's `.env` would be read instead.
    "GCP_PROJECT": "",
    "IMAGE_TAG": "",
    "BASE_URL": "",
    "GOOGLE_SIGN_IN": "",
}


@pytest.fixture(scope="session")
def base_url() -> Iterator[str]:
    # Offline, the pages are still checked, just without their charts; CI must have them.
    subprocess.run(
        ["make", "-C", str(ROOT), "vendor"],
        capture_output=True,
        check=os.environ.get("CI", "").lower() in {"true", "1"},
    )
    script = testing.console_script("observability")
    with testing.live_server(
        [script, "serve", "--host", "{host}", "--port", "{port}"], env=ENV
    ) as url:
        yield url


@pytest.fixture(scope="session")
def google_url() -> Iterator[str]:
    """The app again, with Google sign-in set up."""
    argv = [sys.executable, "-m", "tests.e2e.google_app", "{port}"]
    with testing.live_server(argv, env={**ENV, "PYTHONPATH": str(ROOT)}) as url:
        yield url


@pytest.fixture(scope="session", autouse=True)
def _browser(browser_type: BrowserType) -> None:
    testing.require_browser(browser_type)


@pytest.fixture
def console_errors(page: Page) -> Iterator[list[str]]:
    errors = testing.watch_console(page)
    yield errors
    assert errors == []


@pytest.fixture
def signed_in(page: Page, console_errors: list[str]) -> Page:
    testing.log_in(page, PASSCODE)
    return page
