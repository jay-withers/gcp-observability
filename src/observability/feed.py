"""What the scheduled feeds write and the app reads. Standard library only: the feeds
run with nothing installed."""

from __future__ import annotations

import tomllib
from pathlib import Path

from .deploys import from_run_of_its_repo

REPO = "gcp-observability"

COSTS = "costs"
VULNERABILITIES = "vulnerabilities"
DELIVERY = "delivery"
OPS = "ops-events"

# Each feed's check, as its workflow names it: the log it writes and its title.
CHECKS = {
    "cost-feed": (COSTS, "Cost feed"),
    "vuln-feed": (VULNERABILITIES, "Security feed"),
    "delivery-feed": (DELIVERY, "Delivery feed"),
}

# A run's closing entry carries how many rows went before it, under this key.
COMPLETE = "Complete"


def from_this_repo(run_url: str) -> bool:
    return from_run_of_its_repo(REPO, run_url)


def _listed(name: str) -> list[str]:
    data = tomllib.loads((Path(__file__).parent / "apps.toml").read_text())
    return list(data[name])


def covered_repos() -> list[str]:
    return _listed("feed_repos")


def parked_repos() -> list[str]:
    return _listed("parked_repos")


def release_repos() -> list[str]:
    return _listed("release_repos")
