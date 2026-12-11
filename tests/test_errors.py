"""Grouping error lines into kinds."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from observability.errors import group, signature
from observability.model import ErrorLine

AT = datetime(2026, 1, 1, tzinfo=UTC)


def test_ids_numbers_and_quoted_values_do_not_split_a_kind() -> None:
    one = "2026-01-01 10:00:00,123 ERROR user '42' failed 0123456789abcdef after 3 tries"
    two = "2026-01-02 11:11:11,999 ERROR user 'x' failed fedcba9876543210 after 14 tries"
    assert signature(one) == signature(two)


def test_only_the_first_line_names_a_kind() -> None:
    assert signature("boom\nTraceback one") == signature("boom\nTraceback two")


def test_lines_group_by_workload_with_the_newest_sample() -> None:
    lines = [
        ErrorLine(AT, "p", "health", "ERROR try 1"),
        ErrorLine(AT + timedelta(hours=1), "p", "health", "ERROR try 2"),
        ErrorLine(AT, "p", "health-backup", "ERROR try 3"),
    ]
    [newest, other] = group(lines)
    assert (newest.workload, newest.count, newest.sample) == ("health", 2, "ERROR try 2")
    assert (newest.first, newest.last) == (AT, AT + timedelta(hours=1))
    assert other.workload == "health-backup"


def test_apostrophes_in_words_are_not_read_as_a_quoted_value() -> None:
    assert signature("Can't open the store; won't retry") != signature(
        "Can't send the email; won't retry"
    )


def traceback_of(exception: str) -> str:
    return (
        "Traceback (most recent call last):\n"
        '  File "/app/main.py", line 3, in <module>\n'
        "    run()\n"
        "    ^^^^^\n"
        f"{exception}"
    )


def test_tracebacks_group_and_sample_on_the_exception() -> None:
    lines = [
        ErrorLine(AT, "p", "health", traceback_of("ValueError: no weight")),
        ErrorLine(AT, "p", "health", traceback_of("KeyError: 'sets'")),
    ]
    assert sorted(g.sample for g in group(lines)) == ["KeyError: 'sets'", "ValueError: no weight"]
    assert len({g.signature for g in group(lines)}) == 2


def test_a_chained_traceback_is_named_by_the_last_exception() -> None:
    chained = (
        "ERROR sync failed\n"
        + traceback_of("KeyError: 'a'")
        + "\n\nDuring handling of the above exception, another exception occurred:\n\n"
        + traceback_of("RuntimeError: gave up\n  with detail")
    )
    assert signature(chained) == "RuntimeError: gave up"


def test_prefixed_literals_are_masked() -> None:
    assert signature("bad token b'abc'") == signature("bad token b'xyz'")
