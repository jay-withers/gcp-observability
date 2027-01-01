"""Logging to stdout, as JSON on Cloud Run so Cloud Logging reads each line's severity.

Errors also go to Sentry, if it is set up.
"""

from __future__ import annotations

import atexit
import json
import logging
import os
import sys

from appkit import secretmanager, sentry

from .settings import on_cloud_run, settings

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


def send_errors() -> None:
    """Send our errors to Sentry, when serving real data."""
    cfg = settings()
    if cfg.use_demo:
        return
    try:
        # Elsewhere the stored DSN would report a developer's errors as the deployed app's.
        project = cfg.gcp_project if on_cloud_run() else ""
        dsn = secretmanager.resolve_optional("SENTRY-DSN", project=project) or ""
    except Exception as exc:
        # The type alone: a message could quote the DSN.
        logger.warning("Sentry is off: %s", type(exc).__name__)
        return
    sentry.configure(
        service="gcp-observability",
        version=os.environ.get("IMAGE_TAG", "").strip() or "unknown",
        cloud="gcp",
        environment=cfg.environment,
        dsn=dsn,
        # The MCP SDK catches a crashed tool and logs it itself.
        loggers=["observability", "mcp.server.mcpserver"],
    )
    # The app's lifespan flushes. A second wait at exit would outlast Cloud Run's 10 seconds.
    atexit.unregister(sentry.flush)
