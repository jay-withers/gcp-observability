"""Which source the app reads."""

from __future__ import annotations

from datetime import UTC, datetime

from .demo import DemoSource
from .google import GoogleSource
from .settings import Settings
from .sources import Source


def make_source(cfg: Settings) -> Source:
    if cfg.use_demo:
        return DemoSource(lambda: datetime.now(UTC))
    return GoogleSource(project=cfg.gcp_project, region=cfg.region, environment=cfg.environment)
