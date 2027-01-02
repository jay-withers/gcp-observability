"""What of a failed job's log is sent."""

from __future__ import annotations

import json

from observability.feeds import joblog

LOG = (
    "\ufeff2027-01-02T09:00:01.1000000Z Current runner version: '2.400.0'\n"
    "2027-01-02T09:00:10.1000000Z ##[group]Run make smoke\n"
    "2027-01-02T09:00:10.1000001Z \x1b[36;1mmake smoke\x1b[0m\n"
    "2027-01-02T09:00:10.1000002Z ##[endgroup]\n"
    "2027-01-02T09:00:12.1000000Z \x1b[31mnot ready\x1b[0m: 503\n"
    "  and a second line\n"
    "2027-01-02T09:00:15.1000000Z ##[error]Process completed with exit code 2.\n"
    "2027-01-02T09:00:15.2000000Z Post job cleanup.\n"
    "2027-01-02T09:00:16.1000000Z Cleaning up orphan processes\n"
)
STEP = {"started_at": "2027-01-02T09:00:10Z", "completed_at": "2027-01-02T09:00:15Z"}


def test_only_the_failed_steps_lines_are_kept_without_their_markup() -> None:
    assert joblog.tail(LOG.encode(), STEP).splitlines() == [
        "Run make smoke",
        "make smoke",
        "not ready: 503",
        "  and a second line",
        "Error: Process completed with exit code 2.",
    ]


def test_the_whole_jobs_log_is_used_when_the_step_cant_be_found() -> None:
    later = {"started_at": "2027-01-02T10:00:10Z", "completed_at": "2027-01-02T10:00:15Z"}
    for step in (None, later, {"started_at": None, "completed_at": None}):
        assert joblog.tail(LOG.encode(), step).endswith("Cleaning up orphan processes")


def test_bytes_that_arent_text_and_redrawn_lines_are_tolerated() -> None:
    log = b"2027-01-02T09:00:10.1Z 10%\r50%\r100% \xff\xfe done\r\n\x1b]0;title\x07ok\x00"
    assert joblog.tail(log, None) == "100% \ufffd\ufffd done\nok"


def test_a_long_log_keeps_its_end_within_what_sentry_keeps() -> None:
    log = "start\n" + 'a "quoted" £ line\n' * 2000 + "the reason"
    text = joblog.tail(log.encode(), None)
    assert text.startswith("…")
    assert text.endswith("the reason")
    size = len(json.dumps(text.split("\n"), ensure_ascii=False).encode())
    assert 7_900 < size <= 8_000
    assert joblog.tail(b"x" * 50_000, None).count("x") > 7_900


def test_a_step_whose_start_was_cut_off_keeps_its_end() -> None:
    cut = LOG.encode()[LOG.encode().index(b"not ready") :]
    assert joblog.tail(cut, STEP).splitlines() == ["Error: Process completed with exit code 2."]
