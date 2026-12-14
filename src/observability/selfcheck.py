"""`observability selfcheck`: read every source once, as a page would, changing nothing."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from functools import partial

from appkit import selfcheck as kit

from . import feed
from .settings import apps, secret, settings
from .wiring import make_source


def checks() -> list[kit.Check]:
    source = make_source(settings())
    since = datetime.now(UTC) - timedelta(days=1)
    return [
        ("settings", settings),
        *kit.secret_checks(["APP-PASSCODE"], secret),
        ("logs", source.ping),
        ("checks", partial(source.ops, since)),
        *(
            (f"{name} feed", partial(source.feed, name, since))
            for name in (feed.COSTS, feed.VULNERABILITIES, feed.DELIVERY)
        ),
        *(
            (f"{app.repo} {name}", read)
            for app in apps()
            for name, read in (
                ("job runs", partial(source.runs, app)),
                ("revisions", partial(source.revisions, app)),
                ("requests", partial(source.requests, app, since)),
            )
        ),
    ]


def run() -> int:
    return kit.run(checks())
