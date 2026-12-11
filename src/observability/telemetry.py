"""Logging to stdout, as JSON on Cloud Run so Cloud Logging reads each line's severity."""

from __future__ import annotations

import json
import logging
import sys

from .settings import on_cloud_run, settings


class _CloudFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        # The base class appends the traceback, keeping it in the same entry.
        return json.dumps(
            {
                "severity": record.levelname,
                "message": super().format(record),
                "logger": record.name,
            }
        )


def configure() -> None:
    handler = logging.StreamHandler(sys.stdout)
    if on_cloud_run():
        handler.setFormatter(_CloudFormatter())
    else:
        handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)-7s %(name)s %(message)s"))
    logging.basicConfig(
        level=getattr(logging, settings().log_level.upper(), logging.INFO), handlers=[handler]
    )
    for noisy in ("httpx", "httpcore", "google.auth", "urllib3"):
        logging.getLogger(noisy).setLevel(logging.WARNING)
