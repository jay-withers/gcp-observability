# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with
code in this repository.

`README.md` covers *why*, the pages and first-time setup. This file covers the
traps.

## What this repo does

A dashboard for the Google Cloud apps: FastAPI on one Cloud Run service in
`jaywithers-observability-dev`, shaped like health. It holds no data of its
own and writes nothing; the scheduled feed workflows write the log entries it
reads. Its own errors and page timings also go to Sentry, and so do every repo's failed workflow runs and
the apps' releases, from `schedule-sentry`.

## Nothing Azure

It must work in an Azure outage: no Azure SDK, identity, secret, variable or
workflow input. `tests/test_no_azure.py` searches the code, Terraform,
workflows and Makefile, and the lock file. The shared
`terraform-deploy.yml`, `container-apps-deploy.yml` and
`terraform-unlock.yml` default to Azure, so every call passes `cloud: gcp`.
appkit has no base dependencies; take only its `web`, `gcp`, `mcp` and
`sentry` extras.

## Traps

- **The runtime account's reads are granted in gcp-landingzone**, by the name
  `observability-app`. The deploy identity has no project IAM, so Terraform
  here can't grant them. Renaming the account breaks them.
- **Logs are read through the `estate` log view**, which is all the account may
  read. `resourceNames` must name the view, not the project.
- **Cloud Logging allows 60 reads a minute**, so reads are cached
  (`CACHE_TTL_SECONDS`, a failure for 30s at most), the public `/ready`
  included, and callers arriving together share one. A new read goes through
  `Cached`, and its arguments must hold still between page loads.
- **The overviews make their reads at once** (`Reads.ahead`), then pick each up as they
  render. A new read on one goes in its `summaries_ahead` call, or the page waits for it
  alone; `tests/test_ahead.py` fails if one is missing.
- **`entries.list` can return an empty page with a next page token.** Follow it.
- **A read may fail on any page**: routes call sources through `_read`, which
  gives `None`, and templates then say "Couldn't read". `None` is never shown
  as empty or zero.
- **A read cut short is never shown as whole**: logs carry `truncated`, which
  every count and "none" must honour; the other lists are refused instead.
- **A `deployments` row is shown only with a run URL shaped like one of the repo
  it names** (`deploys.trusted`). That isn't proof the run exists. Every page
  that shows deploys goes through it.
- **No `GCP_PROJECT` means demo data**, which `/ready` refuses on Cloud Run
  unless `DEMO=true`. A new read needs demo data in `demo.py`.
- **Public paths must not end in `z`.** Cloud Run's front end may answer them
  itself, so probes and the smoke test use `/health` and `/ready`.
- **`make deploy` owns the image and env** (`ignore_changes`). A new setting
  goes in both `locals.tf` and, if it can change, `make deploy`.
- **The containers set no `command`**: the image's `ENTRYPOINT` plus `args`.
- **The chart library is fetched, not committed**: the Dockerfile's `ADD` line
  pins it, and `make vendor` reads the URL and hash from there. Pages leave the
  charts out when it is absent.
- **The Google button links to `BASE_URL`, not a relative path.** The app also
  answers on its run.app address, where the flow's cookie would never reach the
  callback. No `BASE_URL`, or no `GOOGLE-SIGN-IN`, means no button.
- **Query strings are dropped from error lines where the logs are read**
  (`google.py`): a sign-in callback's carries Google's code.
- **The release shows beside the name** on signed-in pages (`IMAGE_TAG`), not
  on the sign-in page.
- **`/mcp` (`api/mcp.py`) reads through `Reads`, like the pages**, so it shares
  their cache and read limit, and reuses the views' helpers. A read that fails
  is a `ToolError` or named under `unread`, never none or zero.
- **`/mcp` sends fields by name** (`SENT`): a new field or record type fails
  `tests/test_mcp_records.py` until it is listed there or in its `WITHHELD`.
  Anyone can write into the logs, so no client IP, user agent, credential,
  query string or whole log line is sent: errors go as the Errors page's kinds
  with each line passed through `_sample` (masked, a request as its path, an
  entry with no message as its `_NAMED` fields), and links only to GitHub.
  Never secrets, the passcode or the token.
- **Only `serving()` turns Sentry on**, and only a server calls it. Don't move
  `telemetry.send_errors` to `create_app` or module level: the tests use both.
  The stored DSN is read only on Cloud Run, so a local run never reports as the
  deployed app.
- **A line at ERROR sends its template to Sentry**, never its arguments or an
  exception's message. So log `"read failed: %s", value`, never an f-string, which
  would send the value too.
- **A crashed `/mcp` tool reaches Sentry through `mcp.server.mcpserver`**, the SDK's
  logger. The rest of `mcp` is left out, as one of its ERROR lines has a session ID
  in its text.
- **Stopping takes up to 9 of Cloud Run's 10 seconds**: 6 for open requests, then
  3 for the flush that ends the lifespan (both in `telemetry.py`).
- **`schedule-sentry` finds its starting point in its own past runs**, by the names of its
  two steps (`STEP` in `failures.py` and `releases.py`) and its file (`runs.WORKFLOW`).
  Each step has its own, so one failing doesn't make the other repeat itself.
- **Only a trouble that may pass fails a `schedule-sentry` step.** The next run repeats all
  that a failed one sent, and Sentry drops repeats only for a while, so anything that will
  always be refused is a `Refused`: a warning.
- **GitHub calls a job that ran out of time cancelled**, so its annotations are read to tell.
- **A run's `name` is its title when the workflow sets a `run-name`**, as cd-publish does.
  Name a workflow by its file.
- **Sentry cuts the end off a context over 8,192 bytes**, so a job's log is cut to fit first.
- **Sentry blanks a whole value that contains a word such as "token" or "auth"**, so a log
  goes as a list of lines and loses only those. The scrubber stays on.
- **Sentry lists only the last deploy of each release** and adds a repeat as a second one,
  so deploys are recorded oldest first and skipped when a later one is there.
- **A release is found by job names** in the shared deploy workflow (`deploy / Deploy /
  Deploy` and `Test`). Renaming a job there, or the caller's `deploy` job, stops releases
  without an error.

## Commands

```bash
make install   # mise tools, hooks, dependencies
make test      # pytest; terraform/tests runs with `terraform -chdir=terraform test`
make e2e       # browser tests, installing Chromium
make typecheck # mypy
make lint      # every pre-commit hook
make run       # demo data on PORT (default 8000)
```

CI requires `pre-commit / Pre-commit`, `test / Test` (with ruff, mypy and 90%
total and diff coverage), `terraform / Terraform`, `terraform-plan` and
`container-build`. Conventional Commits.

## Decisions not to re-litigate

- **No alert policies and no uptime check.** An uptime check would keep waking
  a service that scales to zero, and email alerts need an address the repo's
  environment doesn't carry (github-repos `operator_variables`).
- **REST calls through `google-auth`, not the client libraries**: five reads
  don't justify three gRPC SDKs.
- **The feeds (`observability.feeds`) are standard library only**: the workflows
  run them on the runner's Python, installing nothing beside their tokens.
- **A feed's page shows only its newest whole run**, never rows merged across
  runs: each run is a full snapshot, closed by an entry counting its rows.
- **No DAST or treemap**: nothing scans the Google Cloud apps with ZAP, and
  ranked bars say what a treemap would.
- **`/mcp` is read-only**: no tool writes, and it has its own bearer token
  (`MCP-TOKEN`), never the passcode or a Google session.
- **`/mcp` is POST only, with no server stream**: an open one would stop the
  service scaling to zero.
- **`/mcp` has the SDK's DNS-rebinding protection off**: it guards an
  unauthenticated server on localhost, and every request here needs a token no
  browser holds.
