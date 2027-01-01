"""Logging to stdout, as JSON on Cloud Run so Cloud Logging reads each line's severity.

Traces and the same lines also go to an OTLP endpoint, if there is one.
"""

from __future__ import annotations

import json
import logging
import os
import sys
from typing import TYPE_CHECKING

from appkit import telemetry as otlp

from .settings import on_cloud_run, optional_secret, settings

if TYPE_CHECKING:
    from fastapi import FastAPI

# Stopping: how long open requests get, then the flush. Cloud Run allows 10 in all.
REQUESTS_SECONDS = 6
FLUSH_SECONDS = 3

logger = logging.getLogger(__name__)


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


def _demote_export_failures(record: logging.LogRecord) -> bool:
    """Ours to shrug off, where at ERROR they would fill this app's own Errors page."""
    if record.name.startswith("opentelemetry.") and record.levelno > logging.WARNING:
        record.levelno, record.levelname = logging.WARNING, "WARNING"
    return True


def configure() -> None:
    handler = logging.StreamHandler(sys.stdout)
    if on_cloud_run():
        handler.setFormatter(_CloudFormatter())
    else:
        handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)-7s %(name)s %(message)s"))
    handler.addFilter(_demote_export_failures)
    logging.basicConfig(
        level=getattr(logging, settings().log_level.upper(), logging.INFO), handlers=[handler]
    )
    for noisy in ("httpx", "httpcore", "google.auth", "urllib3"):
        logging.getLogger(noisy).setLevel(logging.WARNING)


def export(app: FastAPI) -> None:
    """Send `app`'s traces and our lines, when serving real data with somewhere to send them."""
    cfg = settings()
    if cfg.use_demo or not cfg.otlp_endpoint:
        return
    try:
        otlp.configure(
            service="gcp-observability",
            version=os.environ.get("IMAGE_TAG", "").strip() or "unknown",
            cloud="gcp",
            endpoint=cfg.otlp_endpoint,
            headers={"api-key": optional_secret("OTLP-TOKEN") or ""},
            loggers=["observability", "appkit"],
        )
        otlp.instrument(app)
    except Exception as exc:
        # The type alone: a message could quote the token.
        logger.warning("telemetry is off: %s", type(exc).__name__)
