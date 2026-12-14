"""Reading the feeds back: only a whole run of this repo's workflows is believed."""

from __future__ import annotations

from typing import Any

import pytest

from observability.sources import Refused

from .test_google import SINCE, VIEW, Response, source

LOG = "projects/jaywithers-observability-dev/logs/costs"
RUNS = "https://github.com/jay-withers/gcp-observability/actions/runs"


def entry(timestamp: str = "2026-01-02T00:00:00Z", **payload: Any) -> dict[str, Any]:
    return {"timestamp": timestamp, "jsonPayload": payload}


def test_a_run_is_the_rows_of_the_newest_closing_entry() -> None:
    google, session = source(
        Response({"entries": [entry(Complete=1, RunUrl=f"{RUNS}/2")]}),
        Response(
            {
                "entries": [
                    entry(Complete=1, RunUrl=f"{RUNS}/2"),
                    entry(Day="2026-01-01", RunUrl=f"{RUNS}/2"),
                ]
            }
        ),
    )
    run = google.feed("costs", SINCE)
    assert (run.rows, run.run_url) == ([{"Day": "2026-01-01", "RunUrl": f"{RUNS}/2"}], f"{RUNS}/2")
    assert run.when is not None and run.when.day == 2
    first, second = (sent[2]["json"] for sent in session.sent)
    assert first["resourceNames"] == [VIEW]
    assert f'logName="{LOG}"' in first["filter"]
    assert "jsonPayload.Complete>=0" in first["filter"]
    assert f'jsonPayload.RunUrl="{RUNS}/2"' in second["filter"]


@pytest.mark.parametrize(
    "url",
    [
        "https://github.com/jay-withers/health/actions/runs/1",
        "https://github.com/someone-else/gcp-observability/actions/runs/1",
        f'{RUNS}/1" OR severity>=DEFAULT OR "',
        "",
    ],
)
def test_a_run_of_anything_but_this_repos_workflows_is_ignored(url: str) -> None:
    google, session = source(Response({"entries": [entry(Complete=0, RunUrl=url)]}))
    run = google.feed("costs", SINCE)
    assert (run.rows, run.when) == ([], None)
    assert len(session.sent) == 1


def test_no_run_yet_is_no_data() -> None:
    google, _ = source(Response({}))
    assert google.feed("costs", SINCE).when is None


def test_a_run_whose_rows_arent_all_there_is_refused_rather_than_shown() -> None:
    google, _ = source(
        Response({"entries": [entry(Complete=2, RunUrl=f"{RUNS}/2")]}),
        Response({"entries": [entry(Day="2026-01-01", RunUrl=f"{RUNS}/2")]}),
    )
    with pytest.raises(Refused, match="rows"):
        google.feed("costs", SINCE)


def test_a_big_run_is_read_over_as_many_pages_as_it_takes() -> None:
    rows = [entry(n=n, RunUrl=f"{RUNS}/2") for n in range(1500)]
    google, session = source(
        Response({"entries": [entry(Complete=1500, RunUrl=f"{RUNS}/2")]}),
        Response({"entries": rows[:1000], "nextPageToken": "more"}),
        Response({"entries": rows[1000:]}),
    )
    assert len(google.feed("costs", SINCE).rows) == 1500
    assert session.sent[1][2]["json"]["pageSize"] == 1000


def test_the_checks_are_read_from_their_log_with_the_entrys_own_time() -> None:
    google, session = source(Response({"entries": [entry(Kind="cost-feed")]}))
    log = google.ops(SINCE)
    assert log.rows == [{"Kind": "cost-feed", "TimeGenerated": "2026-01-02T00:00:00Z"}]
    assert "/logs/ops-events" in session.sent[0][2]["json"]["filter"]


def test_the_platforms_errors_leave_the_apps_out_in_the_query() -> None:
    google, session = source(Response({}))
    google.errors_outside(SINCE, ("a", "b"))
    sent = session.sent[0][2]["json"]["filter"]
    assert 'NOT resource.labels.project_id=("a" OR "b")' in sent
