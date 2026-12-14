"""The checkov checks a repository skips, each with the reason its comment gives."""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass

_ID = r"CKV2?_[A-Z0-9_]+"
_INLINE = re.compile(rf"checkov:skip=(?P<id>{_ID})(:(?P<reason>.*))?")
_COMMENT = re.compile(r"(#|//)\s*(?P<text>.*)$")
_CONFIG = re.compile(r"(^|/)(\.checkov\.ya?ml|\.pre-commit-config\.yaml)$|^scripts/checkov.*\.sh$")
_SKIP_KEY = re.compile(r"skip[-_]check")
_LISTED = re.compile(rf"^\s*(-\s*)?[\"']?{_ID}")
REASON_LIMIT = 300


@dataclass(frozen=True)
class Skip:
    path: str
    line: int
    rule: str
    reason: str


def _comment(line: str) -> str:
    found = _COMMENT.search(line)
    return found["text"].rstrip() if found else ""


def _reason(lines: list[str], index: int, first: str) -> str:
    """`first` and the whole-line comments that carry it on."""
    if not first:
        return ""
    parts = [first]
    for line in lines[index + 1 :]:
        text = _comment(line)
        if not line.lstrip().startswith(("#", "//")) or not text:
            break
        if "checkov:skip=" in line or _SKIP_KEY.search(line):
            break
        parts.append(text)
    reason = " ".join(" ".join(parts).split())
    return reason if len(reason) <= REASON_LIMIT else reason[: REASON_LIMIT - 1] + "…"


def _inline(path: str, lines: list[str]) -> list[Skip]:
    return [
        Skip(path, index + 1, found["id"], _reason(lines, index, (found["reason"] or "").strip()))
        for index, line in enumerate(lines)
        if (found := _INLINE.search(line))
    ]


def _listed(path: str, lines: list[str]) -> list[Skip]:
    """Skips listed in a config file, under `skip-check` or passed as `--skip-check`."""
    skips: list[Skip] = []
    open_ = False
    for index, line in enumerate(lines):
        code = line.split("#", 1)[0]
        if _SKIP_KEY.search(code):
            open_ = True
        elif not (open_ and _LISTED.match(code)):
            open_ = open_ and not code.strip()
            continue
        for rule in re.findall(_ID, code):
            reason = _comment(line) or next(
                (
                    _reason(lines, at, _comment(other))
                    for at, other in enumerate(lines)
                    if other.lstrip().startswith(("#", "//"))
                    and re.search(rf"(?<![A-Za-z0-9_]){rule}(?![A-Za-z0-9_])", _comment(other))
                ),
                "",
            )
            skips.append(Skip(path, index + 1, rule, reason))
    return skips


def skips(files: Mapping[str, str]) -> list[Skip]:
    found: list[Skip] = []
    for path, text in sorted(files.items()):
        lines = text.split("\n")
        found += _inline(path, lines)
        if _CONFIG.search(path):
            found += _listed(path, lines)
    return found
