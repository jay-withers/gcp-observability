# gcp-observability

Dashboards for the apps on Google Cloud: deploys, job runs, errors, requests,
error budgets, costs, security findings and delivery. It is the counterpart of
[observability](https://github.com/jay-withers/observability), and uses nothing
from Azure, so it keeps working in an Azure outage.

A Python (FastAPI) app on Cloud Run in `europe-west1`, scaled to zero. People
[sign in](#signing-in) with Google or one shared passcode, and Claude reads it
through a read-only [MCP server](#asking-claude) behind its own token.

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

A fourth, `schedule-sentry`, feeds [Sentry](#failed-workflows-and-releases-in-sentry)
and no page.

**Targets:** availability 99.5% (requests answered without a 5xx) and latency
95% within 1,000 ms. The latency figures are read from Cloud Monitoring's
buckets, so they are close, not exact. health's come from its own log-based metric
(`request_metric` in `apps.toml`), because the failover Worker's check every minute
would hide its visitors. They start on 31 December 2026.

## Signing in

The passcode always works. **Sign in with Google** appears above it once it is
set up, and lets in only the email addresses you list.

To set it up:

1. Open the [Google Auth Platform](https://console.cloud.google.com/auth/overview)
   and pick the project `jaywithers-platform`. One OAuth client serves every app,
   so if another app already uses it, skip to step 5.
2. Choose **Get started**. Give an app name and your email address, and set the
   audience to **External**.
3. Under **Audience**, leave the app in **Testing** (publishing needs a home page and
   a privacy policy), and under **Test users** add everyone who may sign in. An
   **Internal** app has no test users: choose **Make external**, then **Testing**.
4. Under **Data access**, add only the scopes `openid` and `.../auth/userinfo.email`.
5. Under **Clients**, create a client of type **Web application**, or open the one
   there is, and add exactly this authorised redirect URI:

   ```text
   https://observability-gcp.jaywithers.uk/login/google/callback
   ```

6. Write this on one line, with the client's ID and secret, and keep it in your
   password manager (Google shows the secret only once):

   ```json
   {"client_id": "...", "client_secret": "...", "allowed_emails": ["...", "..."]}
   ```

7. Run `make secrets`, then the `GOOGLE-SIGN-IN` command it prints. The command
   waits without saying anything: paste the line, press Enter, then Ctrl-D.
   This prints `OK` if it was stored as valid JSON, without showing it:

   ```bash
   gcloud secrets versions access latest --secret GOOGLE-SIGN-IN \
     --project jaywithers-observability-dev | python3 -m json.tool >/dev/null && echo OK
   ```

8. Start a new revision, so the service reads it:

   ```bash
   gcloud run services update observability --region europe-west1 \
     --project jaywithers-observability-dev --update-env-vars "GOOGLE_SIGN_IN_CHANGED=$(date +%s)"
   ```

9. Open <https://observability-gcp.jaywithers.uk/login>, choose **Sign in with
   Google**, and check you land on the overview.

List Gmail or Google Workspace addresses: for any other, Google can't promise
that the account is still its owner's.

**To add or remove someone**, change the test users in step 3 and `allowed_emails`
in the saved line, then repeat steps 7 and 8. Step 8 signs out anyone removed. If
they know the passcode they can still use it, so change `APP-PASSCODE` too, before
step 8, which then signs everyone out. Then destroy the previous versions, which
are billed until you do.

**To turn it off**, destroy every `GOOGLE-SIGN-IN` version and repeat step 8. The
button goes, and everyone who used it is signed out. Disabling the latest version
hides the button too, but the app then logs a warning whenever it tries to read it.

If the button is missing, look for a `GOOGLE-SIGN-IN` warning in the service's
logs: the app writes one when the line is malformed or can't be read.

## Asking Claude

`/mcp` is a read-only [MCP](https://modelcontextprotocol.io) server, so a Claude
app can answer "did anything fail overnight?" from the same reads as the pages.
It is off until you give it a token.

| Tool | Returns |
| --- | --- |
| `apps_overview` | Each app's status, live release, failing jobs, errors over 7 days and requests over 28 days |
| `deploys` | Deploys over N days (30 at most), for one app or every app |
| `revisions` | One app's Cloud Run revisions |
| `job_runs` | Job runs over N days (30 at most), and the jobs failing now |
| `errors` | Errors over N days (7 at most) grouped by kind, for every app, one app or the platform |
| `requests_and_slos` | Requests, error rate, p95 latency and the two SLOs over 28 days |
| `costs` | Month to date, forecast and the last 30 days by project, service and SKU, for everything, one app or the platform |
| `security_findings` | Each repo's worst finding and counts, and the findings to act on, waiting upstream and waived |
| `feed_checks` | Each feed's newest outcome |
| `shipped` | Features and fixes shipped over 12 weeks, and what is still to go out |
| `time_to_fix` | How long failed deploys and critical and high alerts took to fix, and what is still open |

A read that fails is named in the answer, never given as none or zero. Long
lists come a page at a time, and a cut answer says how to get the rest.

**Never sent:** client IP addresses, user agents, `Authorization` and cookie
values, query strings and whole log lines, since anyone who can reach an app can
write those into its logs. Errors go as kinds, as on the Errors page, with all
of those masked in each sample. A failed request's sample is its method, path
and status, and an entry with no message gives only a few named fields, such as
`error`. Nor are secrets, the passcode or this token, and links go only to
GitHub.

To set it up:

1. Make a long random token (`openssl rand -hex 32`) and keep it in your
   password manager.
2. Store it with the `MCP-TOKEN` command `make secrets` prints.
3. Start a new revision, so the service reads it:

   ```bash
   gcloud run services update observability --region europe-west1 \
     --project jaywithers-observability-dev --update-env-vars "MCP_TOKEN_CHANGED=$(date +%s)"
   ```

4. In claude.ai, add a custom connector with the URL
   `https://observability-gcp.jaywithers.uk/mcp` and the sign-in method
   "API key" with the token. It is sent as `Authorization: Bearer <token>`.
   The custom domain is mapped by hand (DNS in jay-withers/cloudflare), so
   `make url` prints the run.app address instead, which also works.

The token opens `/mcp` only, never the pages, and neither the passcode nor
Google sign-in opens `/mcp`. Without the right one it answers 401; with none set up, 404; and 503
when the secret can't be read.

**The service keeps what it read** until its instance stops, the finding that
there was no token included, which is why step 3 doesn't wait for it to scale
to zero.

To change the token, store a new one as in step 2, disable or destroy the
previous version (only a destroyed one stops being billed), repeat step 3, then
give the connector in claude.ai the new one. To turn `/mcp` off, disable every
`MCP-TOKEN` version and repeat step 3: it then answers 503.

## Errors and slow pages in Sentry

The app sends its own errors and page timings to [Sentry](https://sentry.io) (EU), as the service
`gcp-observability`. Google's logs are unchanged, and nothing here depends on
Sentry: without its address (the DSN), or when it is down, the app works as before.

- **Sent:** each crashed page or `/mcp` tool and each line the app logs at ERROR, with
  the version, environment, logger, the line's fixed text, a crashed page's method and
  route (`/apps/{repo}`, never the address asked for), and the exception's type and
  where in the code it happened. At most 20 an hour, and 5 of one kind.
- **Each page's timing:** its method, route, status and how long it took, and the same for
  each outside call it waited on, by host name only. Not health checks, static files or
  the sign-in callback. A page that waits for another request's read of the same data is
  slow with no call shown.
- **Not sent:** exception messages, the values put into a log line, query strings,
  headers, bodies, cookies, IP addresses, who signed in, anything the dashboards show
  from other apps' logs, and warnings. Demo data, tests and
  `observability selfcheck` send nothing. Nor does `make run` on the real project,
  unless you set `SENTRY_DSN` yourself: the stored one is read only on Cloud Run.

To set it up:

1. In Sentry, open the project's **Settings**, then **Client Keys (DSN)**, and copy the
   DSN. This repo is public, so never put it in a file here.
2. Store it with the `SENTRY-DSN` command `make secrets` prints.
3. Start a new revision, as the app reads it only when it starts:

   ```bash
   gcloud run services update observability --region europe-west1 \
     --project jaywithers-observability-dev --update-env-vars "SENTRY_DSN_CHANGED=$(date +%s)"
   ```

4. Check that a version is stored and `enabled`, since without one the app says nothing:

   ```bash
   gcloud secrets versions list SENTRY-DSN --project jaywithers-observability-dev
   ```

   Then look in the service's logs for a `Sentry is off` warning, which means the DSN
   couldn't be read or is malformed. One that Sentry itself refuses is silent.

To turn it off, disable every `SENTRY-DSN` version and repeat step 3. The app then logs
one `Sentry is off` warning each time it starts.

## Failed workflows and releases in Sentry

`schedule-sentry` reads GitHub's workflow runs and tells Sentry about two things. It asks
to run every 30 minutes, but GitHub starts schedules hours late and drops many; the next
run catches up, up to 48 hours. Nothing notices if the schedule stops altogether. It needs
no Google sign-in and no GitHub App, as the repos are public.

- **Failures:** each job that failed or timed out in a run on a repo's default branch is
  one error in the Sentry project `github`, such as "finances: cd-tag failed at Deploy /
  Test". A job that fails again joins the same issue. A failed deploy is tagged
  `deployment`, with its `version` where that can be told. Runs on pull requests,
  cancelled or passing ones, and this workflow's own failures send nothing.
- **Releases:** each deploy that went live and passed its smoke test is recorded on the
  app's own Sentry project, as a release such as `finances@v0.47.0` deployed to `dev`, so
  an error can be traced to the version it began in.

Failures cover every public repo except archived ones, forks and `parked_repos` in
`src/observability/apps.toml`. Releases cover `release_repos` there. Each run carries on
from where the last successful one stopped. It sends at most 30 failures: the newest, with
a notice of how many were left out. A run that is re-run more than 7 days after it was
first made is missed.

When GitHub or Sentry is down or refuses the token, the run fails and the next one catches
up, which can send some failures twice. One thing that will never be accepted, such as a
repo that can't be read, is skipped with a warning. So are the failures left when Sentry
says to wait more than an hour, as its monthly allowance is spent: they stay on GitHub.

**What leaves GitHub for Sentry:** the names of the repo, workflow, job, step and branch,
what triggered the run, its title (often a commit's), its outcome, links to it, and the
last 8,000 characters or so of the failed step's log. All of it is already public, and
GitHub masks the secrets it knows in logs. Sentry also shows `[Filtered]` for a log line
that mentions a word such as "token" or "password". Sentry keeps its copy when a log is deleted from
GitHub, so cleaning up after a leaked secret includes deleting the Sentry event. For a
release: its version, times and a link.

To set it up:

1. In Sentry, create a project called `github` (platform **Other**) and copy its DSN from
   **Settings**, then **Client Keys (DSN)**.
2. Check that the apps' own projects have the slugs `career`, `finances`,
   `gcp-observability` and `health`.
3. In the organization's settings, create an **organization token**. It can do only what
   CI needs (`org:ci`). Sentry shows it once.
4. Store both on this repo's `dev` environment, before the first run that matters: a run
   without them succeeds, and the next starts from there. Each command waits for a paste:

   ```bash
   gh secret set SENTRY_GITHUB_DSN --env dev --repo jay-withers/gcp-observability
   gh secret set SENTRY_RELEASE_TOKEN --env dev --repo jay-withers/gcp-observability
   ```

5. Run `schedule-sentry` by hand from the Actions tab. The first run looks back two hours.
   A warning that GitHub gave no log means its token may not read other repos' logs: the
   failures still arrive, without them.

To turn off either half, delete its secret: the workflow then says so and skips it. To
turn off both, disable the workflow in the Actions tab.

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

It shows only the passcode. To try Google sign-in locally, fill in `BASE_URL` and
`GOOGLE_SIGN_IN` in a `.env` copied from `.env.example`.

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
3. Set the passcode: run the `APP-PASSCODE` command `make secrets` prints. The
   others are for [Asking Claude](#asking-claude),
   [signing in with Google](#signing-in) and [Sentry](#errors-and-slow-pages-in-sentry), and can wait.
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

Merging releases a tag and publishes the image. Releases deploy
themselves, except one with a major dependency update, or while Terraform is
waiting to be applied or failed: those open a `deploy-pending` issue, and
`cd-publish` deploys them. Each deploy is smoke-tested on `/health` and `/ready`, and rolled back if
that fails. `/ready` reads one log entry as the app's account.

Terraform applies on merge, before the release deploys. A plan that deletes or
replaces anything opens a `terraform-pending` issue instead and waits for
`cd-terraform` to be run by hand. See
[terraform/](terraform/).
