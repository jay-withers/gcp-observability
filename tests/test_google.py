"""The Google Cloud reads, against a stand-in for the authorised HTTP session."""

from __future__ import annotations

import json
from datetime import UTC, date, datetime
from typing import Any

import pytest

from observability.google import GoogleSource
from observability.settings import App, apps
from observability.sources import Refused
from observability.times import parse

APP = App(repo="health", title="Health", project="jaywithers-health-dev", service="health")
VIEW = "projects/jaywithers-observability-dev/locations/europe-west1/buckets/estate/views/_AllLogs"
SINCE = datetime(2026, 1, 1, tzinfo=UTC)


class Response:
    def __init__(self, body: Any, status: int = 200) -> None:
        self.body, self.status_code = body, status

    def json(self) -> Any:
        return self.body


class Session:
    def __init__(self, *responses: Response) -> None:
        self.responses = list(responses)
        self.sent: list[tuple[str, str, dict[str, Any]]] = []

    def request(self, method: str, url: str, **kwargs: Any) -> Response:
        assert kwargs.pop("timeout")
        self.sent.append((method, url, kwargs))
        return self.responses.pop(0)


def source(*responses: Response) -> tuple[GoogleSource, Session]:
    session = Session(*responses)
    return (
        GoogleSource(
            lambda: session,
            project="jaywithers-observability-dev",
            region="europe-west1",
            environment="dev",
        ),
        session,
    )


def test_deploys_are_read_from_the_estate_view_and_follow_empty_pages() -> None:
    payload = {"Repo": "health"}
    google, session = source(
        Response({"nextPageToken": "next"}),
        Response({"entries": [{"jsonPayload": payload, "timestamp": "2026-01-02T00:00:00Z"}]}),
    )
    log = google.deploys(SINCE)
    assert log.rows == [{"TimeGenerated": "2026-01-02T00:00:00Z", **payload}]
    assert not log.truncated
    method, url, kwargs = session.sent[0]
    assert (method, url) == ("POST", "https://logging.googleapis.com/v2/entries:list")
    body = kwargs["json"]
    assert body["resourceNames"] == [VIEW]
    assert 'logName="projects/jaywithers-observability-dev/logs/deployments"' in body["filter"]
    assert 'jsonPayload.Environment="dev"' in body["filter"]
    assert 'timestamp>="2026-01-01T00:00:00Z"' in body["filter"]
    assert session.sent[1][2]["json"]["pageToken"] == "next"


def test_a_refused_call_raises() -> None:
    google, _ = source(Response({"error": {"message": "denied"}}, status=403))
    with pytest.raises(Refused, match="403"):
        google.deploys(SINCE)


def test_error_lines_read_every_payload_shape() -> None:
    def entry(workload: dict[str, str], **payload: Any) -> dict[str, Any]:
        return {
            "timestamp": "2026-01-02T00:00:00.123456789Z",
            "resource": {"type": "cloud_run_revision", "labels": {"project_id": "p", **workload}},
            **payload,
        }

    google, session = source(
        Response(
            {
                "entries": [
                    entry({"service_name": "a"}, textPayload="plain"),
                    entry({"job_name": "b"}, jsonPayload={"message": "structured"}),
                    entry({}, protoPayload={"status": {"message": "audit"}}),
                    entry(
                        {"service_name": "a"},
                        httpRequest={
                            "requestMethod": "GET",
                            "requestUrl": "/x?code=c&state=s",
                            "status": 503,
                        },
                    ),
                    entry({}, jsonPayload={"other": 1}),
                ]
            }
        )
    )
    log = google.errors(SINCE, "p")
    assert [(line.workload, line.message) for line in log.lines] == [
        ("a", "plain"),
        ("b", "structured"),
        ("cloud_run_revision", "audit"),
        ("a", "GET /x → 503"),
        ("cloud_run_revision", '{"other": 1}'),
    ]
    assert not log.truncated
    sent = session.sent[0][2]["json"]["filter"]
    assert "severity>=ERROR" in sent and 'resource.labels.project_id="p"' in sent


@pytest.mark.parametrize(
    ("logged", "shown"),
    [
        ("GET /cb?state=s&code=c failed", "GET /cb failed"),
        ("GET /cb?flag&code=c failed", "GET /cb failed"),
        ("GET '/cb?code=c' failed", "GET '/cb' failed"),
        ("it broke (https://x.test/cb?q=(a)&code=c): 500", "it broke (https://x.test/cb): 500"),
        ("/a?x=1, then /b?y=2.", "/a, then /b."),
        ("Retry? attempts=3", "Retry? attempts=3"),
        ("Really?! Is a=b?", "Really?! Is a=b?"),
        ("bad pattern (?=x) in WHERE id=? AND y=1", "bad pattern (?=x) in WHERE id=? AND y=1"),
    ],
)
def test_query_strings_are_dropped_and_other_text_kept(logged: str, shown: str) -> None:
    entries = [
        {"timestamp": "2026-01-02T00:00:00Z", "textPayload": logged},
        {"timestamp": "2026-01-02T00:00:00Z", "jsonPayload": {"message": logged}},
        {"timestamp": "2026-01-02T00:00:00Z", "protoPayload": {"status": {"message": logged}}},
    ]
    google, _ = source(Response({"entries": entries}))
    assert [line.message for line in google.errors(SINCE, None).lines] == [shown] * 3


def test_a_dumped_entry_is_still_json_without_its_query_strings() -> None:
    payload = {"url": "/cb?q=é&code=c", "said": 'GET "/cb?code=c" failed'}
    entry = {"timestamp": "2026-01-02T00:00:00Z", "jsonPayload": payload}
    google, _ = source(Response({"entries": [entry]}))
    [line] = google.errors(SINCE, None).lines
    assert json.loads(line.message) == {"url": "/cb", "said": 'GET "/cb" failed'}


def test_a_flood_of_errors_is_cut_off_and_said_to_be() -> None:
    entry = {"timestamp": "2026-01-02T00:00:00Z", "textPayload": "x"}
    google, _ = source(Response({"entries": [entry] * 1000, "nextPageToken": "more"}))
    log = google.errors(SINCE, None)
    assert (len(log.lines), log.truncated) == (1000, True)


def test_runs_cover_every_job_and_read_how_each_ended() -> None:
    def execution(name: str, **counts: Any) -> dict[str, Any]:
        return {
            "name": f"projects/p/locations/r/jobs/health-backup/executions/{name}",
            "createTime": "2026-01-02T00:00:00Z",
            **counts,
        }

    google, session = source(
        Response(
            {
                "executions": [
                    execution("ok", succeededCount=1, completionTime="2026-01-02T00:01:00Z"),
                    execution("bad", failedCount=1, completionTime="2026-01-02T00:01:00Z"),
                    execution("stopped", cancelledCount=1, completionTime="2026-01-02T00:01:00Z"),
                    execution("going", runningCount=1),
                ]
            }
        )
    )
    runs = google.runs(APP)
    assert [(r.job, r.execution, r.status, r.seconds) for r in runs] == [
        ("health-backup", "ok", "succeeded", 60.0),
        ("health-backup", "bad", "failed", 60.0),
        ("health-backup", "stopped", "cancelled", 60.0),
        ("health-backup", "going", "running", None),
    ]
    assert session.sent[0][1] == (
        "https://run.googleapis.com/v2/projects/jaywithers-health-dev"
        "/locations/europe-west1/jobs/-/executions"
    )


def test_revisions_show_the_image_tag_newest_first() -> None:
    def revision(number: int, image: str) -> dict[str, Any]:
        return {
            "name": f"projects/p/locations/r/services/health/revisions/health-0000{number}",
            "createTime": f"2026-01-0{number}T00:00:00Z",
            "containers": [{"image": image}],
        }

    google, _ = source(
        Response(
            {"revisions": [revision(1, "repo/placeholder:latest"), revision(2, "r/h:v1@sha256:ab")]}
        )
    )
    assert [(r.name, r.version) for r in google.revisions(APP)] == [
        ("health-00002", "v1"),
        ("health-00001", "latest"),
    ]


def test_requests_read_counts_by_class_and_latency_buckets() -> None:
    def count(code: str, end: str, value: str) -> dict[str, Any]:
        return {
            "metric": {"labels": {"response_code_class": code}},
            "points": [{"interval": {"endTime": end}, "value": {"int64Value": value}}],
        }

    distribution = {
        "bucketOptions": {
            "exponentialBuckets": {"numFiniteBuckets": 3, "growthFactor": 10, "scale": 1}
        },
        "bucketCounts": ["1", "0", "5", "0", "2"],
    }
    google, session = source(
        # A bin ending at midnight belongs to the day before it.
        Response(
            {
                "timeSeries": [
                    count("2xx", "2026-01-03T00:00:00Z", "7"),
                    count("5xx", "2026-01-03T01:00:00Z", "2"),
                ]
            }
        ),
        Response({"timeSeries": [{"points": [{"value": {"distributionValue": distribution}}]}]}),
    )
    traffic = google.requests(APP, SINCE)
    assert traffic.days == {date(2026, 1, 2): {"2xx": 7}, date(2026, 1, 3): {"5xx": 2}}
    assert traffic.latency == [(0.0, 1.0, 1), (10.0, 100.0, 5), (1000.0, float("inf"), 2)]
    method, url, kwargs = session.sent[0]
    assert (method, url) == (
        "GET",
        "https://monitoring.googleapis.com/v3/projects/jaywithers-observability-dev/timeSeries",
    )
    assert 'resource.labels.project_id="jaywithers-health-dev"' in kwargs["params"]["filter"]
    assert 'resource.labels.service_name="health"' in kwargs["params"]["filter"]


def test_an_apps_own_request_metric_gives_both_its_counts_and_its_latency() -> None:
    def series(status_class: str, end: str, *buckets: str) -> dict[str, Any]:
        distribution = {
            "count": str(sum(map(int, buckets))),
            "bucketOptions": {"explicitBuckets": {"bounds": [0.5, 1]}},
            "bucketCounts": list(buckets),
        }
        point = {"interval": {"endTime": end}, "value": {"distributionValue": distribution}}
        return {"metric": {"labels": {"status_class": status_class}}, "points": [point]}

    app = APP.model_copy(update={"request_metric": "health_visitor_requests"})
    google, session = source(
        Response(
            {
                "timeSeries": [
                    series("2", "2026-01-03T00:00:00Z", "3", "1"),
                    series("2", "2026-01-03T01:00:00Z", "2", "0", "1"),
                    series("5", "2026-01-03T01:00:00Z", "1"),
                    # A distribution with nothing in it carries no count.
                    {
                        "points": [
                            {
                                "interval": {"endTime": "2026-01-03T02:00:00Z"},
                                "value": {"distributionValue": {}},
                            }
                        ]
                    },
                ]
            }
        )
    )
    traffic = google.requests(app, SINCE)
    assert traffic.days[date(2026, 1, 2)] == {"2xx": 4}
    assert traffic.days[date(2026, 1, 3)]["2xx"] == 3
    assert traffic.days[date(2026, 1, 3)]["5xx"] == 1
    # Whole buckets: a percentile taken over one bucket's parts would be wrong.
    assert sorted(traffic.latency) == [
        (0.0, 500.0, 6),
        (500.0, 1000.0, 1),
        (1000.0, float("inf"), 1),
    ]
    [(_, _, kwargs)] = session.sent
    wanted = 'metric.type="logging.googleapis.com/user/health_visitor_requests"'
    assert wanted in kwargs["params"]["filter"]
    assert 'resource.labels.project_id="jaywithers-health-dev"' in kwargs["params"]["filter"]
    assert kwargs["params"]["aggregation.groupByFields"] == "metric.labels.status_class"


def test_health_is_measured_without_the_workers_checks() -> None:
    assert {a.repo: a.request_metric for a in apps() if a.request_metric} == {
        "health": "health_visitor_requests"
    }


def test_explicit_latency_buckets_are_read_too() -> None:
    distribution = {
        "bucketOptions": {"explicitBuckets": {"bounds": [10, 20]}},
        "bucketCounts": ["0", "4"],
    }
    google, _ = source(
        Response({}),
        Response({"timeSeries": [{"points": [{"value": {"distributionValue": distribution}}]}]}),
    )
    assert google.requests(APP, SINCE).latency == [(10.0, 20.0, 4)]


def test_ping_is_one_small_read() -> None:
    google, session = source(Response({"nextPageToken": "never followed"}))
    google.ping()
    [(_, _, kwargs)] = session.sent
    assert kwargs["json"]["pageSize"] == 1
    assert kwargs["json"]["resourceNames"] == [VIEW]


def test_no_credentials_is_a_failed_read_not_a_crash_at_start() -> None:
    def no_session() -> Any:
        raise RuntimeError("no credentials")

    google = GoogleSource(no_session, project="p", region="r", environment="dev")
    with pytest.raises(RuntimeError):
        google.ping()


def test_a_payload_cannot_pose_as_the_entrys_own_time() -> None:
    entry = {"timestamp": "2026-01-02T00:00:00Z", "jsonPayload": {"TimeGenerated": "forged"}}
    google, _ = source(Response({"entries": [entry]}))
    assert google.deploys(SINCE).rows == [{"TimeGenerated": "2026-01-02T00:00:00Z"}]


def test_a_time_out_of_range_is_no_time() -> None:
    assert parse("9999-12-31T23:59:59-23:59") is None


def test_a_deploy_read_that_stops_short_says_so() -> None:
    google, _ = source(*[Response({"nextPageToken": "more"}) for _ in range(20)])
    assert google.deploys(SINCE).truncated


def test_a_list_too_long_to_finish_is_refused_rather_than_cut() -> None:
    google, _ = source(*[Response({"nextPageToken": "more"}) for _ in range(60)])
    with pytest.raises(Refused, match="pages"):
        google.runs(APP)


def test_a_revision_deployed_by_digest_takes_its_version_from_the_environment() -> None:
    container = {
        "image": "ghcr.io/jay-withers/health@sha256:abc",
        "env": [{"name": "OTHER", "value": "x"}, {"name": "IMAGE_TAG", "value": "v2.3.4"}],
    }
    revision = {
        "name": "a/revisions/health-1",
        "createTime": "2026-01-01T00:00:00Z",
        "containers": [container],
    }
    google, _ = source(Response({"revisions": [revision]}))
    assert google.revisions(APP)[0].version == "v2.3.4"
