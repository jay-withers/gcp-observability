"""The app. /health never reads anything, so a refused API can't restart it."""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from appkit import csrf, headers, health
from fastapi import Depends, FastAPI
from fastapi.routing import APIRoute
from fastapi.staticfiles import StaticFiles

from .. import telemetry
from ..settings import on_cloud_run, secret, settings
from ..sources import Cached, Source
from ..wiring import make_source
from . import deps, routes


@asynccontextmanager
async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
    """Resolve the passcode at startup; a changed secret needs a restart."""
    if settings().require_passcode:
        secret("APP-PASSCODE")
    yield


def _alias_probes(app: FastAPI) -> None:
    """Serve appkit's probes without the `z`: Cloud Run's front end reserves some such paths."""
    probes = {r.path: r.endpoint for r in app.routes if isinstance(r, APIRoute)}
    for name in ("health", "ready"):
        app.add_api_route(f"/{name}", probes[f"/{name}z"], include_in_schema=False)


def create_app(source: Source | None = None) -> FastAPI:
    cfg = settings()
    app = FastAPI(
        title="observability",
        lifespan=lifespan,
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
    )
    # Cached: Cloud Logging allows 60 reads a minute, and /ready is public.
    app.state.source = cached = Cached(source or make_source(cfg), cfg.cache_ttl_seconds)

    def ready() -> None:
        if source is None and on_cloud_run() and cfg.use_demo and not cfg.demo:
            raise RuntimeError("GCP_PROJECT is not set, so this would serve demo data")
        cached.ping()

    # Before headers, so a cross-site refusal carries the security headers too.
    csrf.install(app)
    headers.install(app)
    health.install(app, environment=cfg.environment, ready=ready)
    _alias_probes(app)

    app.include_router(routes.public)
    app.include_router(routes.router, dependencies=[Depends(deps.gate.require_session)])
    app.mount("/static", StaticFiles(directory=routes.STATIC_DIR), name="static")
    app.mount("/vendor", StaticFiles(directory=cfg.vendor_dir, check_dir=False), name="vendor")
    return app


# Here as well as in the CLI: `--reload` serves from a child that only imports this.
telemetry.configure()
app = create_app()
