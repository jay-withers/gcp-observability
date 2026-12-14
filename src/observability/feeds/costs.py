"""Daily cost per project, service and SKU, from the billing export in BigQuery."""

from __future__ import annotations

import re
from typing import Any
from urllib.parse import urlencode

from .http import FeedError, Fetch, expect

BIGQUERY = "https://bigquery.googleapis.com/bigquery/v2/projects"
DATASET = "billing_export"
LOCATION = "europe-west1"
# This month, and the 30 days before the last 30.
DAYS = 62
MAX_PAGES = 100
_TABLE = re.compile(r"gcp_billing_export_v1_[0-9A-F_]+")

QUERY = """
SELECT
  CAST(DATE(usage_start_time) AS STRING) AS day,
  IFNULL(project.id, '') AS project_id,
  service.description AS service_name,
  sku.description AS sku_name,
  currency,
  SUM(cost) AS gross,
  SUM(cost) + SUM(IFNULL((SELECT SUM(c.amount) FROM UNNEST(credits) AS c), 0)) AS net
FROM `{table}`
WHERE DATE(usage_start_time) >= DATE_SUB(CURRENT_DATE(), INTERVAL {days} DAY)
GROUP BY day, project_id, service_name, sku_name, currency
ORDER BY day, project_id, service_name, sku_name
"""


def read(fetch: Fetch, token: str, project: str) -> list[dict[str, Any]] | None:
    """None when the export hasn't made its table yet."""

    def call(method: str, url: str, body: Any = None) -> dict[str, Any]:
        response = expect(fetch(method, url, token=token, body=body), url)
        answer: dict[str, Any] = response.json()
        return answer

    base = f"{BIGQUERY}/{project}"
    listed = call("GET", f"{base}/datasets/{DATASET}/tables?maxResults=1000")
    names = sorted(
        name
        for t in listed.get("tables", [])
        if _TABLE.fullmatch(name := t["tableReference"]["tableId"])
    )
    if not names:
        return None
    query = QUERY.format(table=f"{project}.{DATASET}.{names[-1]}", days=DAYS)
    page = call(
        "POST",
        f"{base}/queries",
        {"query": query, "useLegacySql": False, "location": LOCATION, "timeoutMs": 60000},
    )
    rows: list[dict[str, Any]] = []
    for _ in range(MAX_PAGES):
        if page.get("jobComplete"):
            fields = [f["name"] for f in page["schema"]["fields"]]
            for row in page.get("rows", []):
                value = dict(zip(fields, (cell["v"] for cell in row["f"]), strict=True))
                rows.append(
                    {
                        "Day": value["day"],
                        "Project": value["project_id"],
                        "Service": value["service_name"],
                        "Sku": value["sku_name"],
                        "Currency": value["currency"],
                        "Cost": round(float(value["net"]), 6),
                        "Gross": round(float(value["gross"]), 6),
                    }
                )
            if not page.get("pageToken"):
                return rows
        more = {"location": LOCATION, "timeoutMs": 60000}
        if page.get("pageToken"):
            more["pageToken"] = page["pageToken"]
        page = call("GET", f"{base}/queries/{page['jobReference']['jobId']}?{urlencode(more)}")
    raise FeedError("the billing query didn't finish")
