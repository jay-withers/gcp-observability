"""Configuration and secret resolution.

Secrets come from the environment, then `.env`, then Secret Manager, so
`make run` needs no Google Cloud.
"""

from __future__ import annotations

import os
import re
import tomllib
from functools import cache, lru_cache
from pathlib import Path

from appkit import secretmanager
from pydantic import BaseModel, Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class App(BaseModel, frozen=True):
    repo: str
    title: str
    project: str
    service: str
    # A log-based metric of each request's seconds, by `status_class`, for an app whose
    # traffic includes checks that would drown its visitors. Empty means Cloud Run's own.
    request_metric: str = ""


class Settings(BaseSettings):
    """Non-secret configuration. Anything in this class is safe in a log line."""

    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    # Goes into a log filter, so it is held to a plain slug.
    environment: str = "dev"

    # The observability project: the log view and the metrics scope. Empty means demo data.
    gcp_project: str = ""
    region: str = "europe-west1"
    demo: bool = False
    # gcp-landingzone's billing budget, in the billing account's currency.
    monthly_budget: float = 5

    # Where people open the app, for Google sign-in. Empty hides its button, and anything
    # but an origin counts as empty rather than stopping the passcode too.
    base_url: str = ""

    # Where traces and logs are sent over OTLP/HTTP. Empty sends none.
    otlp_endpoint: str = ""

    require_passcode: bool = True
    # Absent means a key derived from the passcode, so a scale from zero logs nobody out.
    cookie_secret: str = ""
    cookie_max_age_seconds: int = 60 * 60 * 24 * 30

    cache_ttl_seconds: int = 120
    vendor_dir: str = "vendor"
    log_level: str = Field(default="INFO")

    @field_validator("base_url")
    @classmethod
    def _origin(cls, value: str) -> str:
        found = re.fullmatch(r"(https?://[\w.-]+(?::\d+)?)/?", value.strip())
        return found.group(1) if found else ""

    @field_validator("environment")
    @classmethod
    def _slug(cls, value: str) -> str:
        if not (value.isascii() and value.replace("-", "").isalnum()):
            raise ValueError("ENVIRONMENT must be letters, digits and hyphens")
        return value

    @property
    def use_demo(self) -> bool:
        return self.demo or not self.gcp_project


def on_cloud_run() -> bool:
    return bool(os.environ.get("K_SERVICE") or os.environ.get("CLOUD_RUN_JOB"))


@lru_cache(maxsize=1)
def settings() -> Settings:
    return Settings()


@lru_cache(maxsize=1)
def apps() -> tuple[App, ...]:
    data = tomllib.loads((Path(__file__).parent / "apps.toml").read_text())
    return tuple(App(**entry) for entry in data["app"])


@cache
def secret(name: str) -> str:
    """Resolve a secret by its hyphenated Secret Manager name, raising if it is absent."""
    return secretmanager.resolve(name, project=settings().gcp_project)


@cache
def optional_secret(name: str) -> str | None:
    """Resolve a secret that may not be set, or None. Auth and network errors still raise."""
    return secretmanager.resolve_optional(name, project=settings().gcp_project)
