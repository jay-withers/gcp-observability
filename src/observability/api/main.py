"""The app. /health never reads anything, so a refused API can't restart it."""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from appkit import csrf, headers, health
from appkit.mcp import BearerGate, session_manager
from appkit.telemetry import flush
from fastapi import Depends, FastAPI
from fastapi.routing import APIRoute
from fastapi.staticfiles import StaticFiles
from starlette.routing import Route

from .. import telemetry
from ..settings import on_cloud_run, optional_secret, secret, settings
from ..sources import Cached, Source
from ..wiring import make_source
from . import deps, feed_pages, mcp, page, routes


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    """Resolve the passcode at startup (a changed one needs a restart), and serve /mcp."""
    try:
        if settings().require_passcode:
            secret("APP-PASSCODE")
        async with app.state.mcp.run():
            yield
    finally:
        flush(telemetry.FLUSH_SECONDS * 1000)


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
        if on_cloud_run() and not (cfg.gcp_project or cfg.demo):
            raise RuntimeError("GCP_PROJECT is not set, so this would serve demo data")
        cached.ping()

    # Before headers, so a cross-site refusal carries the security headers too.
    csrf.install(app)
    headers.install(app)
    health.install(app, environment=cfg.environment, ready=ready)
    _alias_probes(app)

    # Outside the routers: its own token, never the session cookie.
    app.state.mcp = session_manager(
        "gcp-observability", instructions=mcp.instructions(cfg.use_demo), tools=mcp.tools(cached)
    )
    gate = BearerGate(app.state.mcp.handle_request, lambda: optional_secret("MCP-TOKEN"))
    app.router.routes.append(Route("/mcp", gate))

    app.include_router(routes.public)
    for router in (routes.router, feed_pages.router):
        app.include_router(router, dependencies=[Depends(deps.gate.require_session)])
    app.mount("/static", StaticFiles(directory=page.STATIC_DIR), name="static")
    app.mount("/vendor", StaticFiles(directory=cfg.vendor_dir, check_dir=False), name="vendor")
    return app


# Here as well as in the CLI: `--reload` serves from a child that only imports this.
telemetry.configure()
app = create_app()


def serving() -> FastAPI:
    """`app`, sending telemetry. Only a server calls this, so importing the module sends none."""
    telemetry.export(app)
    return app
