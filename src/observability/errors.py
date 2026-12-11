"""Grouping error lines, so a crash loop reads as one kind of error with a count."""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime

from .model import ErrorLine

_STAMP = re.compile(r"^\s*\[?\d{4}-\d\d-\d\d[T ][\d:.,]+Z?\]?\s*")
_QUOTED = re.compile(r"'[^']*'|\"[^\"]*\"")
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


def signature(message: str) -> str:
    """What makes two lines the same error: the first line, with the values masked."""
    first = message.split("\n", 1)[0].rstrip("\r")
    masked = _QUOTED.sub("…", _STAMP.sub("", first, count=1))
    # UUIDs first, so their hex segments aren't masked piecemeal.
    return _DIGITS.sub("N", _HEX.sub("…", _UUID.sub("…", masked)))[:200]


def group(lines: Iterable[ErrorLine]) -> list[Group]:
    """The kinds of error, most recently seen first."""
    groups: dict[tuple[str, str, str], Group] = {}
    for line in sorted(lines, key=lambda x: x.when):
        key = (line.project, line.workload, signature(line.message))
        found = groups.get(key)
        if found is None:
            groups[key] = Group(*key, line.message[:300], 1, line.when, line.when)
        else:
            found.count += 1
            found.last = line.when
            found.sample = line.message[:300]
    return sorted(groups.values(), key=lambda g: g.last, reverse=True)
