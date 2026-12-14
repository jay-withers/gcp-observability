# gcp-observability

Dashboards for the apps on Google Cloud: deploys, job runs, errors, requests,
error budgets, costs, security findings and delivery. It is the counterpart of
[observability](https://github.com/jay-withers/observability), and uses nothing
from Azure, so it keeps working in an Azure outage.

A Python (FastAPI) app on Cloud Run in `europe-west1`, scaled to zero, behind
one shared passcode.

## Pages

| Page | Shows | Read from |
| --- | --- | --- |
| Overview | A tile per app and per view | everything below |
| An app | A tile each for its deploys, jobs, errors and requests, each opening a page for that app alone | |
| Deploys | Deploy outcomes over 30 days, and each service's revisions | the `deployments` log, Cloud Run |
| Jobs | Job runs over 30 days | Cloud Run job executions |
| Errors | Lines at ERROR or worse over 7 days, grouped by kind | the `estate` log view |
| Requests and SLOs | Requests, error rate, availability and latency over 28 days | Cloud Monitoring |
| Costs | Month to date, forecast and the last 30 days, after credits | the `costs` log |
| Platform | Tiles for the feeds' checks, and the platform project's costs and errors | the `ops-events` log and the above |
| Security | Open code scanning and Dependabot alerts per repo | the `vulnerabilities` log |
| Delivery | What has shipped, what is still to go out, and time to fix | the `delivery` and `vulnerabilities` logs, deploys |

A page that can't read something says so in that section and shows the rest.

The apps are listed in `src/observability/apps.toml`. To add one, add its
entry: `repo` (the name its deploys record), `title`, `project` and `service`.

**Which deploy rows are shown:** only those whose `RunUrl` is shaped like a
GitHub Actions run of the `jay-withers` repo it names. The run isn't looked up,
so this drops malformed rows but is no proof against a forged one: anyone who
can write log entries can write one.

## Feeds

Three scheduled workflows write what the app can't read for itself, so it never
holds a GitHub token:

| Workflow | Daily (UTC) | Reads |
| --- | --- | --- |
| `schedule-costs` | 05:23 | the billing export in BigQuery |
| `schedule-vulnerabilities` | 05:47 | GitHub security alerts |
| `schedule-delivery` | 06:11 | GitHub releases and changes |

The security and delivery feeds cover `feed_repos` in
`src/observability/apps.toml`. A page shows only rows from this repo's own
workflow runs. The budget shown on Costs is the `monthly_budget` setting.

**Targets:** availability 99.5% (requests answered without a 5xx) and latency
95% within 1,000 ms. The latency figures are read from Cloud Monitoring's
buckets, so they are close, not exact.

## Run it

```bash
mise trust && make install
make run    # http://localhost:8000, passcode "local", made-up data
make test
make e2e    # browser tests, installing Chromium
```

`make run` needs no Google credentials. To read the real project instead, sign
in with `gcloud auth application-default login` and run
`GCP_PROJECT=jaywithers-observability-dev make run`.

## First-time setup

The project, deploy identity, state bucket, log bucket and image proxy are
[gcp-landingzone](https://github.com/jay-withers/gcp-landingzone)'s, and the
repo's `dev` environment variables are
[github-repos](https://github.com/jay-withers/github-repos)'. Then, in order:

1. Apply this repo's Terraform: run `cd-terraform` from the Actions tab.
2. In gcp-landingzone's `bootstrap`, grant the account Terraform output as
   `runtime_service_account_email` (`observability-app`), and apply:
   - `roles/logging.viewAccessor` on the log view <!-- docs-check: ignore -->
     `projects/jaywithers-observability-dev/locations/europe-west1/buckets/estate/views/_AllLogs` <!-- docs-check: ignore -->
   - `roles/monitoring.viewer` on `jaywithers-observability-dev` <!-- docs-check: ignore -->
   - `roles/run.viewer` on the `apps` folder <!-- docs-check: ignore -->
3. Set the passcode: run the command `make secrets` prints.
4. Once a release has published the image, make the package
   `gcp-observability/observability` **public** (GitHub → Packages → package
   settings): a new one is private, and Cloud Run has no pull secret.
5. Run `cd-publish` with the release's tag.
6. For costs, switch on the Cloud Billing **standard usage cost** export into
   the `billing_export` dataset.
7. For security and delivery, install a GitHub App on the `feed_repos` with
   only these permissions, all read-only: metadata, contents, code scanning
   alerts and Dependabot alerts. Set the variable `SECURITY_FEED_APP_ID` and
   the secret `SECURITY_FEED_APP_KEY` on the `dev` environment. Until then both
   workflows skip. Keep the App read-only: its key isn't limited to those repos
   the way the token each run makes is.
8. Run the three `schedule-` workflows by hand, or wait for the morning.

## Deploys

Merging releases a tag and publishes the image. Renovate's releases deploy
themselves; any other opens a `deploy-pending` issue, and `cd-publish` deploys
it. Each deploy is smoke-tested on `/health` and `/ready`, and rolled back if
that fails. `/ready` reads one log entry as the app's account.

Terraform plans on merge and is applied by running `cd-terraform`. See
[terraform/](terraform/).
