"""The end of a failed job's log, as plain text."""

from __future__ import annotations

import json
import re
from typing import Any

# Bytes of JSON: Sentry cuts the end off a context over 8,192, and the end matters most.
LIMIT = 8_000
_STAMP = re.compile(r"\ufeff?(\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d)\.\d+Z ?")
_ANSI = re.compile(r"\x1b(\[[0-?]*[ -/]*[@-~]|\][^\x07\x1b]*(\x07|\x1b\\)?|.)")
_CONTROL = re.compile(r"[\x00-\x08\x0b-\x1f\x7f]")
_END_GROUP = re.compile(r"(##\[|::)endgroup(\]|::)")
_MARKER = re.compile(r"##\[(group|command|debug|notice)\]|::group::")
_ERROR = "##[error]"


def _of_step(lines: list[tuple[str, str]], step: dict[str, Any] | None) -> list[str]:
    """The step's own lines, told by their times, as the log doesn't name its steps."""
    if not step or not step.get("started_at") or not step.get("completed_at"):
        return []
    start, end = step["started_at"][:19], step["completed_at"][:19]
    own = [text for second, text in lines if start <= second <= end]
    # Times are whole seconds, so the next step's first lines can be in the last one.
    errors = [index for index, text in enumerate(own) if text.startswith(_ERROR)]
    return own[: errors[-1] + 1] if errors else own


def _plain(line: str) -> str:
    if line.startswith(_ERROR):
        return "Error: " + line.removeprefix(_ERROR)
    return _MARKER.sub("", line, count=1)


def _size(text: str) -> int:
    return len(json.dumps(text.split("\n"), ensure_ascii=False).encode())


def _end(text: str) -> str:
    if _size(text) <= LIMIT:
        return text
    text = text[-LIMIT:]
    while (over := _size(f"…{text}") - LIMIT) > 0:
        # No character takes more than four bytes, so this never cuts too much.
        text = text[max(1, over // 4) :]
    return f"…{text}"


def tail(log: bytes, step: dict[str, Any] | None) -> str:
    """The failed step's lines, or the whole job's when they can't be found."""
    lines: list[tuple[str, str]] = []
    second = ""
    for raw in log.decode(errors="replace").split("\n"):
        if stamp := _STAMP.match(raw):
            second, raw = stamp[1], raw[stamp.end() :]
        # A progress bar redraws its line, so only its last state is wanted.
        text = _CONTROL.sub("", _ANSI.sub("", raw.rstrip("\r").rpartition("\r")[2]))
        lines.append((second, text))
    kept = _of_step(lines, step) or [text for _, text in lines]
    return _end("\n".join(_plain(line) for line in kept if not _END_GROUP.match(line)).strip("\n"))
