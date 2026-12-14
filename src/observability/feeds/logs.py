"""Writing rows to a log in the observability project."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from datetime import UTC, datetime
from typing import Any

from .. import feed, times
from .http import Fetch, expect

WRITE = "https://logging.googleapis.com/v2/entries:write"
BATCH = 500


class Writer:
    def __init__(self, fetch: Fetch, token: str, project: str, run_url: str) -> None:
        self._fetch = fetch
        self._token = token
        self._project = project
        self._run_url = run_url

    def write(self, log: str, rows: Sequence[Mapping[str, Any]]) -> None:
        when = times.stamp(datetime.now(UTC))
        for start in range(0, len(rows), BATCH):
            body = {
                "logName": f"projects/{self._project}/logs/{log}",
                "resource": {"type": "global"},
                "entries": [
                    {
                        "jsonPayload": {**row, "RunUrl": self._run_url},
                        "timestamp": when,
                        # Logging drops a repeat of one, so a retried batch isn't counted twice.
                        "insertId": f"{self._run_url.rsplit('/runs/', 1)[-1]}-{start + index}",
                    }
                    for index, row in enumerate(rows[start : start + BATCH])
                ],
            }
            expect(self._fetch("POST", WRITE, token=self._token, body=body), WRITE)

    def snapshot(self, log: str, rows: Sequence[Mapping[str, Any]]) -> None:
        """The whole of one run. The closing entry goes last, so a part-written run is ignored."""
        self.write(log, rows)
        body = {
            "logName": f"projects/{self._project}/logs/{log}",
            "resource": {"type": "global"},
            "entries": [{"jsonPayload": {feed.COMPLETE: len(rows), "RunUrl": self._run_url}}],
        }
        expect(self._fetch("POST", WRITE, token=self._token, body=body), WRITE)
