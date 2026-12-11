"""Grouping error lines, so a crash loop reads as one kind of error with a count."""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime

from .model import ErrorLine

_STAMP = re.compile(r"^\s*\[?\d{4}-\d\d-\d\d[T ][\d:.,]+Z?\]?\s*")
# A single quote beside a letter is an apostrophe.
_QUOTED = re.compile(r"(?<!\w)[bBrR]{0,2}'[^'\n]*'(?!\w)|\"[^\"]*\"")
_UUID = re.compile(r"\b[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}\b", re.IGNORECASE)
_HEX = re.compile(r"\b(?=[0-9a-f]*\d)[0-9a-f]{8,}\b", re.IGNORECASE)
_DIGITS = re.compile(r"[0-9]+")


@dataclass
class Group:
    project: str
    workload: str
    signature: str
    sample: str
    count: int
    first: datetime
    last: datetime


def headline(message: str) -> str:
    """The line that says what went wrong: a traceback's exception, else the first."""
    lines = message.split("\n")
    for index in range(len(lines) - 1, -1, -1):
        if lines[index].startswith("Traceback (most recent call last)"):
            # The frames are indented; the exception is the first line after them that isn't.
            for line in lines[index + 1 :]:
                if line.strip() and not line[0].isspace():
                    return line.rstrip()
            break
    return lines[0].rstrip()


def signature(message: str) -> str:
    """What makes two lines the same error: the headline, with the values masked."""
    masked = _QUOTED.sub("…", _STAMP.sub("", headline(message), count=1))
    # UUIDs first, so their hex segments aren't masked piecemeal.
    return _DIGITS.sub("N", _HEX.sub("…", _UUID.sub("…", masked)))[:200]


def group(lines: Iterable[ErrorLine]) -> list[Group]:
    """The kinds of error, most recently seen first."""
    groups: dict[tuple[str, str, str], Group] = {}
    for line in sorted(lines, key=lambda x: x.when):
        key = (line.project, line.workload, signature(line.message))
        found = groups.get(key)
        if found is None:
            groups[key] = Group(*key, headline(line.message)[:300], 1, line.when, line.when)
        else:
            found.count += 1
            found.last = line.when
            found.sample = headline(line.message)[:300]
    return sorted(groups.values(), key=lambda g: g.last, reverse=True)
