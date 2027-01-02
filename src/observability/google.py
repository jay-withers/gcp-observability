"""Reads from Cloud Logging, Cloud Run and Cloud Monitoring, as the runtime account."""

from __future__ import annotations

import json
import re
import threading
from collections import Counter
from collections.abc import Callable, Iterator
from datetime import UTC, datetime, timedelta
from functools import cache
from typing import Any

from . import feed, times
from .model import DeployLog, ErrorLine, ErrorLog, FeedRun, OpsLog, Revision, Run, Traffic
from .settings import App
from .sources import Refused

LOGGING = "https://logging.googleapis.com/v2/entries:list"
RUN = "https://run.googleapis.com/v2"
MONITORING = "https://monitoring.googleapis.com/v3"

TIMEOUT_SECONDS = 20
MAX_ENTRIES = 1000
MAX_PAGES = 20
# A feed's run is read whole, so more than any run should hold.
MAX_FEED_ENTRIES = MAX_ENTRIES * MAX_PAGES
# Cloud Run keeps up to 1000 executions a job.
MAX_LIST_PAGES = 60

# Up to the space or quote that ends it, but not the punctuation or closing bracket of
# the text around it, or a dumped entry's escaped quote.
_QUERY = re.compile(r"""\?[\w.~%+&;\[\]-]+=(?:(?:[^\s"'<>\\]|\\(?!["']))*[^\s"'<>\\)\].,:;])?""")


_opening = threading.Lock()


def authorised_session() -> Any:
    """A session carrying Application Default Credentials."""
    # `cache` alone lets reads that start together each open one.
    with _opening:
        return _open_session()


@cache
def _open_session() -> Any:
    import google.auth
    from google.auth.transport.requests import AuthorizedSession

    credentials, _ = google.auth.default(scopes=["https://www.googleapis.com/auth/cloud-platform"])
    return AuthorizedSession(credentials)


def _version(container: dict[str, Any]) -> str:
    name = container.get("image", "").partition("@")[0].rsplit("/", 1)[-1]
    if tag := name.partition(":")[2]:
        return str(tag)
    # Cloud Run may keep only the digest; `make deploy` sets this beside the image.
    env = {e.get("name"): e.get("value", "") for e in container.get("env", [])}
    return str(env.get("IMAGE_TAG", ""))


def _message(entry: dict[str, Any]) -> str:
    # A sign-in callback's query string carries Google's code, wherever it was logged.
    return _QUERY.sub("", _text(entry))


def _text(entry: dict[str, Any]) -> str:
    if text := entry.get("textPayload"):
        return str(text)
    payload = entry.get("jsonPayload") or {}
    if message := payload.get("message"):
        return str(message)
    if status := entry.get("protoPayload", {}).get("status", {}).get("message"):
        return str(status)
    if request := entry.get("httpRequest"):
        return (
            f"{request.get('requestMethod', '')} {request.get('requestUrl', '')}"
            f" → {request.get('status', '')}"
        )
    return json.dumps(payload or entry.get("protoPayload", {}))


def _buckets(distribution: dict[str, Any]) -> Iterator[tuple[float, float, int]]:
    """The non-empty buckets: the first is below the first bound, the last has no upper one."""
    options = distribution.get("bucketOptions", {})
    if exponential := options.get("exponentialBuckets"):
        bounds = [
            float(exponential["scale"]) * float(exponential["growthFactor"]) ** i
            for i in range(int(exponential["numFiniteBuckets"]) + 1)
        ]
    elif linear := options.get("linearBuckets"):
        bounds = [
            float(linear.get("offset", 0)) + float(linear["width"]) * i
            for i in range(int(linear["numFiniteBuckets"]) + 1)
        ]
    else:
        bounds = [float(b) for b in options.get("explicitBuckets", {}).get("bounds", [])]
    for index, count in enumerate(distribution.get("bucketCounts", [])):
        if int(count):
            lower = bounds[index - 1] if index else 0.0
            upper = bounds[index] if index < len(bounds) else float("inf")
            yield lower, upper, int(count)


class GoogleSource:
    def __init__(
        self,
        session: Callable[[], Any] = authorised_session,
        *,
        project: str,
        region: str,
        environment: str,
    ) -> None:
        # Called per read, so missing credentials fail a section, not the start-up.
        self._session = session
        self._project = project
        self._region = region
        self._environment = environment
        self._view = f"projects/{project}/locations/{region}/buckets/estate/views/_AllLogs"

    def _call(self, method: str, url: str, **kwargs: Any) -> dict[str, Any]:
        response = self._session().request(method, url, timeout=TIMEOUT_SECONDS, **kwargs)
        if response.status_code != 200:
            raise Refused(f"{response.status_code} from {url}")
        body: dict[str, Any] = response.json()
        return body

    def _entries(self, filter_: str, limit: int) -> tuple[list[dict[str, Any]], bool]:
        """Newest first. A page can be empty and still have a successor."""
        body = {
            "resourceNames": [self._view],
            "filter": filter_,
            "orderBy": "timestamp desc",
            "pageSize": min(limit, MAX_ENTRIES),
        }
        entries: list[dict[str, Any]] = []
        for _ in range(MAX_PAGES):
            page = self._call("POST", LOGGING, json=dict(body))
            entries += page.get("entries", [])
            token = page.get("nextPageToken")
            if not token or len(entries) >= limit:
                break
            body["pageToken"] = token
        return entries[:limit], bool(token)

    def deploys(self, since: datetime) -> DeployLog:
        # Only this project's log: another app's identity can't write to it by accident.
        entries, truncated = self._entries(
            f'logName="projects/{self._project}/logs/deployments"'
            f' AND jsonPayload.Environment="{self._environment}"'
            f' AND timestamp>="{times.stamp(since)}"',
            MAX_ENTRIES,
        )
        # The entry's own time last: a payload can't be trusted to carry one.
        rows = [{**e.get("jsonPayload", {}), "TimeGenerated": e.get("timestamp")} for e in entries]
        return DeployLog(rows, truncated)

    def _log(self, name: str, since: datetime) -> str:
        return (
            f'logName="projects/{self._project}/logs/{name}" AND timestamp>="{times.stamp(since)}"'
        )

    def feed(self, name: str, since: datetime) -> FeedRun:
        base = self._log(name, since)
        closing, _ = self._entries(f"{base} AND jsonPayload.{feed.COMPLETE}>=0", 50)
        for entry in closing:
            payload = entry.get("jsonPayload", {})
            url, count = str(payload.get("RunUrl", "")), payload.get(feed.COMPLETE)
            when = times.parse(entry.get("timestamp"))
            # Checked before it goes into the next filter: the URL's shape allows no quote.
            if when and isinstance(count, int | float) and feed.from_this_repo(url):
                break
        else:
            return FeedRun([], None, "")
        entries, truncated = self._entries(
            f'{base} AND jsonPayload.RunUrl="{url}"', MAX_FEED_ENTRIES
        )
        rows = [
            payload for e in entries if feed.COMPLETE not in (payload := e.get("jsonPayload", {}))
        ]
        # Entries can arrive late, and part of a run would pass for all of it.
        if truncated or len(rows) != count:
            raise Refused(f"{len(rows)} of the {name} run's {int(count)} rows were read")
        return FeedRun(rows, when, url)

    def ops(self, since: datetime) -> OpsLog:
        entries, truncated = self._entries(self._log(feed.OPS, since), MAX_ENTRIES)
        rows = [{**e.get("jsonPayload", {}), "TimeGenerated": e.get("timestamp")} for e in entries]
        return OpsLog(rows, truncated)

    def errors(self, since: datetime, project: str | None) -> ErrorLog:
        return self._errors(
            since, f' AND resource.labels.project_id="{project}"' if project else ""
        )

    def errors_outside(self, since: datetime, projects: tuple[str, ...]) -> ErrorLog:
        names = " OR ".join(f'"{p}"' for p in projects)
        return self._errors(since, f" AND NOT resource.labels.project_id=({names})")

    def _errors(self, since: datetime, scope: str) -> ErrorLog:
        filter_ = f'severity>=ERROR AND timestamp>="{times.stamp(since)}"{scope}'
        entries, truncated = self._entries(filter_, MAX_ENTRIES)
        lines = []
        for entry in entries:
            resource = entry.get("resource", {})
            labels = resource.get("labels", {})
            if when := times.parse(entry.get("timestamp")):
                lines.append(
                    ErrorLine(
                        when=when,
                        project=labels.get("project_id", ""),
                        workload=labels.get("service_name")
                        or labels.get("job_name")
                        or resource.get("type", ""),
                        message=_message(entry),
                    )
                )
        return ErrorLog(lines, truncated)

    def ping(self) -> None:
        since = datetime.now(UTC) - timedelta(hours=1)
        self._call(
            "POST",
            LOGGING,
            json={
                "resourceNames": [self._view],
                "filter": f'timestamp>="{times.stamp(since)}"',
                "pageSize": 1,
            },
        )

    def _list(self, url: str, field: str, **params: Any) -> list[dict[str, Any]]:
        items: list[dict[str, Any]] = []
        for _ in range(MAX_LIST_PAGES):
            page = self._call("GET", url, params=dict(params))
            items += page.get(field, [])
            if not (token := page.get("nextPageToken")):
                return items
            params["pageToken"] = token
        # Part of a list would pass for the whole, and its order isn't promised.
        raise Refused(f"more than {MAX_LIST_PAGES} pages from {url}")

    def _app_path(self, app: App) -> str:
        return f"{RUN}/projects/{app.project}/locations/{self._region}"

    def runs(self, app: App) -> list[Run]:
        runs = []
        # `-` is every job in the project.
        for item in self._list(
            f"{self._app_path(app)}/jobs/-/executions", "executions", pageSize=100
        ):
            parts = item.get("name", "").split("/")
            created = times.parse(item.get("createTime"))
            if created is None or len(parts) < 4:
                continue
            finished = times.parse(item.get("completionTime"))
            if finished is None:
                status = "running"
            elif item.get("failedCount"):
                status = "failed"
            elif item.get("cancelledCount"):
                status = "cancelled"
            else:
                status = "succeeded"
            started = times.parse(item.get("startTime")) or created
            seconds = (finished - started).total_seconds() if finished else None
            runs.append(Run(parts[-3], parts[-1], status, created, seconds))
        return sorted(runs, key=lambda r: r.created, reverse=True)

    def revisions(self, app: App) -> list[Revision]:
        url = f"{self._app_path(app)}/services/{app.service}/revisions"
        revisions = []
        for item in self._list(url, "revisions", pageSize=100):
            if created := times.parse(item.get("createTime")):
                containers = item.get("containers") or [{}]
                revisions.append(
                    Revision(
                        item.get("name", "").rsplit("/", 1)[-1],
                        _version(containers[0]),
                        created,
                    )
                )
        return sorted(revisions, key=lambda r: r.created, reverse=True)

    def _series(
        self, app: App, metric: str, since: datetime, end: datetime, **aggregation: Any
    ) -> list[dict[str, Any]]:
        # Through the observability project, which is every app project's metrics scope.
        url = f"{MONITORING}/projects/{self._project}/timeSeries"
        params: dict[str, Any] = {
            "filter": f'metric.type="{metric}"'
            ' AND resource.type="cloud_run_revision"'
            f' AND resource.labels.project_id="{app.project}"'
            f' AND resource.labels.service_name="{app.service}"',
            "interval.startTime": times.stamp(since),
            "interval.endTime": times.stamp(end),
            "aggregation.perSeriesAligner": "ALIGN_DELTA",
            "aggregation.crossSeriesReducer": "REDUCE_SUM",
            **{f"aggregation.{key}": value for key, value in aggregation.items()},
        }
        return self._list(url, "timeSeries", **params)

    def requests(self, app: App, since: datetime) -> Traffic:
        now = datetime.now(UTC)
        # The next whole hour, so the hourly bins fall on the hour.
        end = now.replace(minute=0, second=0, microsecond=0) + timedelta(hours=1)
        if app.request_metric:
            return self._own_metric(app, since, end)
        days: dict[Any, dict[str, int]] = {}
        for series in self._series(
            app,
            "run.googleapis.com/request_count",
            since,
            end,
            alignmentPeriod="3600s",
            groupByFields="metric.labels.response_code_class",
        ):
            code = series.get("metric", {}).get("labels", {}).get("response_code_class", "")
            for point in series.get("points", []):
                if finished := times.parse(point["interval"]["endTime"]):
                    day = days.setdefault((finished - timedelta(seconds=1)).date(), {})
                    day[code] = day.get(code, 0) + int(point["value"].get("int64Value", 0))
        window = f"{int((end - since).total_seconds())}s"
        latency = [
            bucket
            for series in self._series(
                app, "run.googleapis.com/request_latencies", since, end, alignmentPeriod=window
            )
            for point in series.get("points", [])
            for bucket in _buckets(point["value"].get("distributionValue", {}))
        ]
        return Traffic(days, latency)

    def _own_metric(self, app: App, since: datetime, end: datetime) -> Traffic:
        """Counts and latency from one distribution, whose values are seconds."""
        days: dict[Any, dict[str, int]] = {}
        latency: Counter[tuple[float, float]] = Counter()
        for series in self._series(
            app,
            f"logging.googleapis.com/user/{app.request_metric}",
            since,
            end,
            alignmentPeriod="3600s",
            groupByFields="metric.labels.status_class",
        ):
            code = series.get("metric", {}).get("labels", {}).get("status_class", "") + "xx"
            for point in series.get("points", []):
                distribution = point["value"].get("distributionValue", {})
                if finished := times.parse(point["interval"]["endTime"]):
                    day = days.setdefault((finished - timedelta(seconds=1)).date(), {})
                    day[code] = day.get(code, 0) + int(distribution.get("count", 0))
                for low, high, count in _buckets(distribution):
                    latency[low * 1000, high * 1000] += count
        return Traffic(days, [(low, high, count) for (low, high), count in latency.items()])
