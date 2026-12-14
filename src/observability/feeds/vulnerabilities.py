"""Every covered repo's open findings and checkov skips, as `vulnerabilities` rows.

An `off` row names each source a repo has switched off. A repo with no findings and both on
gets a `none` row, so clean reads apart from never reached.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from typing import Any

from ..deploys import OWNER
from .github import GitHub
from .skips import skips

# A quality alert has only its plain severity, which says nothing about risk.
_QUALITY = {"error": "low", "warning": "note", "note": "note"}


def _row(repo: str, **values: Any) -> dict[str, Any]:
    row: dict[str, Any] = {
        "Repo": repo,
        "Tool": "",
        "Severity": "",
        "State": "open",
        "RuleId": "",
        "CveId": "",
        "Package": "",
        "Fixable": False,
        "Location": "",
        "Summary": "",
        "AlertUrl": "",
        "CreatedAt": None,
    }
    return {**row, **values}


def _code(repo: str, alert: dict[str, Any]) -> dict[str, Any]:
    tool = (alert["tool"].get("name") or "unknown").lower()
    instance = alert.get("most_recent_instance") or {}
    # Only Trivy writes "Package:" and "Fixed Version:" lines.
    message = (instance.get("message") or {}).get("text") or "" if tool == "trivy" else ""
    package = re.search(r"Package: ([^\n]+)", message)
    fixed = re.search(r"Fixed Version: ([^\n]*)", message)
    location = instance.get("location") or {}
    start = location.get("start_line")
    rule = alert["rule"]
    identifier = rule.get("id") or ""
    plain = rule.get("severity") or ""
    return _row(
        repo,
        Tool=tool,
        Severity=rule.get("security_severity_level") or _QUALITY.get(plain, plain),
        RuleId=identifier,
        CveId=identifier if re.match(r"(CVE|GHSA)-", identifier, re.IGNORECASE) else "",
        Package=package[1].strip() if package else "",
        Fixable=bool(fixed and fixed[1].strip()),
        Location=(location.get("path") or "") + (f":{start}" if start else ""),
        Summary=rule.get("description") or "",
        AlertUrl=alert.get("html_url") or "",
        CreatedAt=alert.get("created_at"),
    )


def _dependabot(repo: str, alert: dict[str, Any]) -> dict[str, Any]:
    advisory = alert["security_advisory"]
    dependency = alert.get("dependency") or {}
    severity = advisory.get("severity") or ""
    ghsa = advisory.get("ghsa_id") or ""
    return _row(
        repo,
        Tool="dependabot",
        Severity="medium" if severity == "moderate" else severity,
        RuleId=ghsa,
        CveId=advisory.get("cve_id") or ghsa,
        Package=(dependency.get("package") or {}).get("name") or "",
        Fixable=(alert.get("security_vulnerability") or {}).get("first_patched_version")
        is not None,
        Location=dependency.get("manifest_path") or "",
        Summary=advisory.get("summary") or "",
        AlertUrl=alert.get("html_url") or "",
        CreatedAt=alert.get("created_at"),
    )


def read(github: GitHub, repos: Sequence[str]) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for repo in repos:
        code = github.alerts(repo, "code-scanning", "state=open")
        dependabot = github.alerts(repo, "dependabot", "state=open")
        sha, files = github.files(repo)
        found = [_code(repo, a) for a in code or []]
        found += [_dependabot(repo, a) for a in dependabot or []]
        found += [
            _row(
                repo,
                Tool="checkov",
                Severity="waived",
                State="accepted",
                RuleId=skip.rule,
                Location=f"{skip.path}:{skip.line}",
                Summary=skip.reason or "no reason given",
                AlertUrl=f"https://github.com/{OWNER}/{repo}/blob/{sha}/{skip.path}#L{skip.line}",
            )
            for skip in skips(files)
        ]
        # A source that is off scanned nothing, which must never read as clean.
        sources = (("code scanning", code), ("Dependabot", dependabot))
        found += [_row(repo, Tool="off", RuleId=name) for name, alerts in sources if alerts is None]
        rows += found or [_row(repo, Tool="none")]
    return rows
