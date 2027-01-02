"""The GitHub reads both GitHub feeds make, with a read-only App token."""

from __future__ import annotations

import io
import re
import tarfile
from typing import Any

from ..deploys import OWNER
from .http import FeedError, Fetch, Response, expect

API = "https://api.github.com"
JSON = "application/vnd.github+json"
LOG_BYTES = 1_000_000
MAX_PAGES = 200
# A source that is switched off; any other refusal fails the run.
_OFF = re.compile(
    r"no analysis found|Advanced Security must be enabled|Code (scanning|Security)"
    r" (is not|must be) enabled|Dependabot alerts are (disabled|not enabled)",
    re.IGNORECASE,
)
_NEXT = re.compile(r'<([^>]+)>;\s*rel="next"')
# What may hold a checkov skip.
_SCANNED = re.compile(r"(^|/)(Dockerfile[^/]*|[^/]*\.(tf|ya?ml))$|^scripts/checkov[^/]*\.sh$")


class GitHub:
    def __init__(self, fetch: Fetch, token: str) -> None:
        self._fetch = fetch
        self._token = token

    def _get(self, url: str, accept: str = JSON) -> Response:
        return self._fetch("GET", url, token=self._token, accept=accept)

    def url(self, repo: str, path: str) -> str:
        return f"{API}/repos/{OWNER}/{repo}/{path}"

    def json(self, repo: str, path: str) -> Any:
        url = self.url(repo, path)
        return expect(self._get(url), url).json()

    def pages(self, url: str, first: Response | None = None, key: str = "") -> list[dict[str, Any]]:
        """Every page of a list, which some answers hold under `key`."""
        items: list[dict[str, Any]] = []
        response = first or self._get(url)
        for _ in range(MAX_PAGES):
            page = expect(response, url).json()
            items += page[key] if key else page
            found = _NEXT.search(response.headers.get("Link") or "")
            if not found:
                return items
            url = found.group(1)
            if not url.startswith(f"{API}/"):
                raise FeedError("a next page somewhere other than GitHub's API")
            response = self._get(url)
        raise FeedError(f"more than {MAX_PAGES} pages of one list")

    def alerts(self, repo: str, source: str, query: str) -> list[dict[str, Any]] | None:
        """None when the source is off for the repo."""
        url = self.url(repo, f"{source}/alerts?{query}&per_page=100")
        first = self._get(url)
        off = first.status in (403, 404) and _OFF.search(first.body.decode(errors="replace"))
        return None if off else self.pages(url, first)

    def text(self, repo: str, path: str) -> str | None:
        url = self.url(repo, f"contents/{path}")
        response = self._get(url, accept="application/vnd.github.raw+json")
        return None if response.status == 404 else expect(response, url).body.decode()

    def annotations(self, repo: str, job: int) -> list[str]:
        """What GitHub says beside a job, which is a check run of the same ID."""
        url = self.url(repo, f"check-runs/{job}/annotations?per_page=100")
        return [note["message"] or "" for note in self.pages(url)]

    def log(self, repo: str, job: int) -> Response:
        """Its body is only the end of a long log."""
        url = self.url(repo, f"actions/jobs/{job}/logs")
        return self._fetch("GET", url, token=self._token, accept=JSON, last=LOG_BYTES)

    def files(self, repo: str) -> tuple[str, dict[str, str]]:
        """The default branch's commit and the files that may hold a skip, read in memory."""
        url = self.url(repo, "tarball")
        body = expect(self._get(url), url).body
        sha, files = "HEAD", {}
        with tarfile.open(fileobj=io.BytesIO(body), mode="r:gz") as archive:
            for member in archive:
                top, _, path = member.name.partition("/")
                sha = top.rsplit("-", 1)[-1]
                # Regular files only: a link is never followed.
                if member.isfile() and _SCANNED.search(path):
                    reader = archive.extractfile(member)
                    if reader:
                        files[path] = reader.read().decode(errors="replace")
        return sha, files
