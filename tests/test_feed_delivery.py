"""The delivery feed: what each repo shipped and the serious vulnerabilities it fixed."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from observability.feeds import delivery
from observability.feeds.github import GitHub

from .fake_api import FakeApi, answer

NOW = datetime(2026, 12, 14, tzinfo=UTC)
CD_TAG = 'elif git diff --quiet "$prev_tag"..HEAD -- src/ Dockerfile; then\n'


def commit(sha: str, title: str, day: int, author: str = "Jay") -> dict[str, Any]:
    return {
        "sha": sha,
        "commit": {
            "message": f"{title}\n\nbody",
            "author": {"name": author, "email": "x@example.com"},
            "committer": {"date": f"2026-12-{day:02}T10:00:00Z"},
        },
    }


def alert(state: str, created: int, fixed: int | None, severity: str = "high") -> dict[str, Any]:
    return {
        "tool": {"name": "Trivy"},
        "rule": {"id": "CVE-2026-1", "security_severity_level": severity},
        "state": state,
        "created_at": f"2026-11-{created:02}T00:00:00Z",
        "fixed_at": f"2026-11-{fixed:02}T00:00:00Z" if fixed else None,
        "html_url": "https://github.com/jay-withers/health/security/code-scanning/1",
    }


def routes(**changes: Any) -> dict[str, Any]:
    commits = [
        commit("e", "fix(deps): bump", 9, "renovate[bot]"),
        commit("d", "docs: words", 8),
        commit("c", "feat: unreleased yet", 7),
        commit("b", "fix: a bug (#12)", 6),
        commit("a", "feat: a thing (#11)", 5),
    ]
    return {
        "commits?since": commits,
        "commits?path=src": [commits[3], commits[4]],
        "commits?path=Dockerfile": [],
        "/tags": [
            {"name": "v1.1.0", "commit": {"sha": "b"}},
            {"name": "v1", "commit": {"sha": "b"}},
        ],
        "/contents/": answer(CD_TAG.encode()),
        "severity=critical": [],
        "severity=high": [],
        "dependabot/alerts": [],
    } | changes


def read(changes: dict[str, Any] | None = None) -> list[dict[str, Any]]:
    return delivery.read(GitHub(FakeApi(routes(**(changes or {}))), "t"), ["health"], NOW)


def test_each_change_carries_the_first_release_that_holds_it() -> None:
    rows = {r["Summary"]: r for r in read()}
    assert set(rows) == {
        "fix(deps): bump",
        "feat: unreleased yet",
        "fix: a bug (#12)",
        "feat: a thing (#11)",
    }
    assert rows["fix(deps): bump"]["Kind"] == "renovate"
    assert rows["feat: unreleased yet"]["ReleasedAt"] is None
    first = rows["feat: a thing (#11)"]
    assert (first["Version"], first["ReleasedAt"]) == ("v1.1.0", "2026-12-06T10:00:00Z")
    assert first["Url"] == "https://github.com/jay-withers/health/pull/11"


def test_a_change_outside_the_image_has_no_version() -> None:
    rows = read({"commits?path=src": []})
    assert {r["Version"] for r in rows} == {""}


def test_a_repo_with_no_release_paths_versions_everything() -> None:
    rows = read({"/contents/": answer({"message": "Not Found"}, 404)})
    assert {r["Version"] for r in rows if r["ReleasedAt"]} == {"v1.1.0"}


def test_a_vulnerability_is_fixed_only_once_every_alert_of_it_is() -> None:
    fixed = [
        r
        for r in read({"severity=high": [alert("fixed", 1, 3), alert("fixed", 2, 5)]})
        if r["Kind"] == "vuln-fixed"
    ]
    assert [(r["Summary"], r["StartedAt"], r["HappenedAt"]) for r in fixed] == [
        ("CVE-2026-1", "2026-11-01T00:00:00Z", "2026-11-05T00:00:00Z")
    ]
    still = read({"severity=high": [alert("fixed", 1, 3), alert("open", 2, None)]})
    assert not [r for r in still if r["Kind"] == "vuln-fixed"]
    # Back after being fixed, it counts again.
    again = read({"severity=high": [alert("fixed", 1, 3), alert("fixed", 10, 12)]})
    assert len([r for r in again if r["Kind"] == "vuln-fixed"]) == 2
