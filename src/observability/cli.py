"""One entrypoint: `observability serve|selfcheck`."""

from __future__ import annotations

import argparse
import contextlib
import signal

from . import telemetry


class _Terminated(SystemExit):
    pass


def _terminate(signum: int, _frame: object) -> None:
    raise _Terminated(f"terminated by signal {signum}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="observability")
    sub = parser.add_subparsers(dest="command", required=True)
    serve = sub.add_parser("serve", help="run the web application")
    # S104: Cloud Run reaches the container from outside it.
    serve.add_argument("--host", default="0.0.0.0")  # noqa: S104
    serve.add_argument("--port", type=int, default=8000)
    serve.add_argument("--reload", action="store_true", help="reload on edit, for local work")
    sub.add_parser("selfcheck", help="read every source once, doing nothing")
    args = parser.parse_args(argv)

    telemetry.configure()
    if args.command == "selfcheck":
        from . import selfcheck

        return selfcheck.run()

    import uvicorn

    signal.signal(signal.SIGTERM, _terminate)
    # SIGTERM is how Cloud Run stops an idle instance, so not a failure.
    with contextlib.suppress(_Terminated):
        uvicorn.run(
            "observability.api.main:serving",
            factory=True,
            host=args.host,
            port=args.port,
            reload=args.reload,
            access_log=False,
            # Its loggers then reach the root handler `telemetry` set up.
            log_config=None,
            # Seconds. Cloud Run allows 10 after SIGTERM, and the flush that follows takes up to 5.
            timeout_graceful_shutdown=3,
        )
    return 0
