"""The costs feed: the billing export in BigQuery, written to the `costs` log."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from observability.feeds import costs
from observability.feeds.__main__ import main

from .fake_api import FakeApi, answer

RUN = "https://github.com/jay-withers/gcp-observability/actions/runs/9/attempts/1"
TABLE = "gcp_billing_export_v1_0A1B2C_3D4E5F_6A7B8C"
FIELDS = ["day", "project_id", "service_name", "sku_name", "currency", "gross", "net"]


def tables(*names: str) -> dict[str, Any]:
    return {"tables": [{"tableReference": {"tableId": n}} for n in names]} if names else {}


def result(*rows: list[str], **more: Any) -> dict[str, Any]:
    return {
        "jobComplete": True,
        "jobReference": {"jobId": "job1", "location": "europe-west1"},
        "schema": {"fields": [{"name": n} for n in FIELDS]},
        "rows": [{"f": [{"v": v} for v in row]} for row in rows],
        **more,
    }


def row(day: str, net: str = "0.5") -> list[str]:
    return [day, "jaywithers-health-dev", "Cloud Run", "CPU", "GBP", "1.5", net]


def run(api: FakeApi, tmp_path: Path) -> int:
    env = {
        "GCP_EVENTS_PROJECT": "events-project",
        "RUN_URL": RUN,
        "GOOGLE_ACCESS_TOKEN": "g-token",
        "GITHUB_OUTPUT": str(tmp_path / "out"),
        "GITHUB_STEP_SUMMARY": str(tmp_path / "summary"),
    }
    return main(["costs"], env, api)


def test_each_row_is_logged_and_the_run_closes_with_their_count(tmp_path: Path) -> None:
    api = FakeApi(
        {
            "/datasets/billing_export/tables": tables(TABLE),
            "/queries": result(row("2026-12-13"), pageToken="next"),
            "/queries/job1": result(row("2026-12-14", "0")),
            "entries:write": {},
        }
    )
    assert run(api, tmp_path) == 0
    *rows, last = api.written("costs")
    assert [(r["Day"], r["Cost"], r["Gross"]) for r in rows] == [
        ("2026-12-13", 0.5, 1.5),
        ("2026-12-14", 0.0, 1.5),
    ]
    assert rows[0]["Project"] == "jaywithers-health-dev"
    assert {r["RunUrl"] for r in [*rows, last]} == {RUN}
    assert last["Complete"] == 2
    query = next(body["query"] for _, url, body in api.sent if url.endswith("/queries"))
    assert f"`events-project.billing_export.{TABLE}`" in query
    # Amounts stay out of the public run summary.
    summary = (tmp_path / "summary").read_text()
    assert "2 row" in summary and "0.5" not in summary


def test_no_export_table_yet_writes_no_costs_and_says_so(tmp_path: Path) -> None:
    api = FakeApi({"/datasets/billing_export/tables": tables()})
    assert run(api, tmp_path) == 0
    assert not api.written("costs")
    assert "status=no data" in (tmp_path / "out").read_text()
    assert "no export table" in (tmp_path / "summary").read_text()


def test_a_refused_query_fails_the_run(tmp_path: Path) -> None:
    api = FakeApi(
        {
            "/datasets/billing_export/tables": tables(TABLE),
            "/queries": answer({}, 403),
        }
    )
    assert run(api, tmp_path) == 1
    assert not api.written("costs")


def test_no_result_column_takes_the_name_of_one_of_the_exports_records() -> None:
    # `GROUP BY project` would then be ambiguous between the alias and the record.
    aliases = set(re.findall(r"\bAS (\w+)", costs.QUERY))
    assert aliases and not aliases & {"project", "service", "sku", "location", "labels"}
