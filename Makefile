TF_DIR := terraform
ENV ?= dev

IMAGE_REGISTRY ?= ghcr.io/jay-withers/gcp-observability
IMAGE_TAG ?= $(shell git rev-parse --short HEAD)
# `file` means the ?= default fired rather than the caller passing one.
IMAGE_TAG_EXPLICIT := $(filter-out file,$(origin IMAGE_TAG))

TF_OUTPUT = terraform -chdir=$(TF_DIR) output -raw
TF_INIT = terraform -chdir=$(TF_DIR) init -reconfigure -backend-config=backends/$(ENV).hcl
GCP_WHERE = --project "$$($(TF_OUTPUT) project_id)" --region "$$($(TF_OUTPUT) region)"

# The Dockerfile pins what both the image and a local run serve.
ECHARTS_URL = $(shell grep -o 'https://[^ ]*echarts\.min\.js' Dockerfile)
ECHARTS_SHA = $(shell sed -n 's|^ADD --checksum=sha256:\([0-9a-f]*\).*|\1|p' Dockerfile)

.DEFAULT_GOAL := help

.PHONY: help install lint test e2e typecheck run vendor selfcheck build push deploy deployed-tag smoke url logs init fmt validate plan apply secrets

help: ## Show this help
	@grep -E '^[a-zA-Z0-9_-]+:.*?## .*$$' $(MAKEFILE_LIST) \
		| awk 'BEGIN {FS = ":.*?## "}; {printf "  \033[36m%-14s\033[0m %s\n", $$1, $$2}'

install: ## Install mise tools, pre-commit hooks and Python dependencies
	mise install
	pre-commit install
	pre-commit install --hook-type commit-msg
	uv sync --extra dev

test: ## Run the test suite
	# --extra dev: pytest is an extra, which `uv run` doesn't install.
	uv run --extra dev pytest

# `--with-deps` is left to CI: it needs root for apt.
e2e: ## Install Playwright's Chromium and run the browser tests in tests/e2e/
	uv run --extra dev playwright install chromium
	uv run --extra dev pytest tests/e2e

typecheck: ## Type-check src/ and tests/ with mypy (config in pyproject.toml)
	uv run --extra dev mypy

lint: ## Run every pre-commit hook against every file
	pre-commit run --all-files

vendor: vendor/echarts.min.js ## Fetch the chart library the pages serve

vendor/echarts.min.js: Dockerfile
	@mkdir -p vendor
	curl -fsSL --retry 3 -o $@.part "$(ECHARTS_URL)"
	echo "$(ECHARTS_SHA)  $@.part" | sha256sum -c -
	mv $@.part $@

# Browsers treat localhost as secure, so the Secure cookie works over http.
# A failed chart download only costs the charts.
run: ## Serve on PORT (default 8000), passcode "local"; demo data unless GCP_PROJECT is set
	-@$(MAKE) --no-print-directory vendor
	APP_PASSCODE=$${APP_PASSCODE:-local} uv run observability serve --reload --port "$(or $(PORT),8000)"

selfcheck: ## Read every source once as the app would (GCP_PROJECT and credentials needed for real ones)
	uv run observability selfcheck

# Cloud Run runs amd64 only; an arm64 image fails with exec format error.
build: ## Build the image for linux/amd64 (set IMAGE_TAG, defaults to the git SHA)
	docker buildx build --platform linux/amd64 --load \
		-t $(IMAGE_REGISTRY)/observability:$(IMAGE_TAG) .

push: ## Push the image to ghcr.io (needs write:packages)
	gh auth token | docker login ghcr.io -u $$(gh api user --jq .login) --password-stdin
	docker push $(IMAGE_REGISTRY)/observability:$(IMAGE_TAG)

# No default tag: the local SHA may never have been pushed.
deploy: ## Roll an image tag onto the service (IMAGE_TAG required)
	@if [ -z "$(IMAGE_TAG_EXPLICIT)" ]; then \
		echo "error: pass a tag explicitly, e.g. make deploy IMAGE_TAG=v0.1.0" >&2; exit 1; fi
	@case "$(IMAGE_TAG)" in latest|main|unset) \
		echo "error: $(IMAGE_TAG) is a moving tag, so a rollback couldn't say what was live." >&2; exit 1;; esac
	$(TF_INIT)
	base_url="$$($(TF_OUTPUT) base_url)"; \
	if [ -z "$$base_url" ]; then \
		echo "error: Terraform has no base_url output yet: run cd-terraform first." >&2; exit 1; fi; \
	otlp_endpoint="$$($(TF_OUTPUT) otlp_endpoint)" || { \
		echo "error: Terraform has no otlp_endpoint output yet: run cd-terraform first." >&2; exit 1; }; \
	gcloud run services update "$$($(TF_OUTPUT) service_name)" $(GCP_WHERE) \
		--image "$$($(TF_OUTPUT) image_repository):$(IMAGE_TAG)" \
		--update-env-vars "IMAGE_TAG=$(IMAGE_TAG),GCP_PROJECT=$$($(TF_OUTPUT) project_id),BASE_URL=$$base_url,OTLP_ENDPOINT=$$otlp_endpoint"

# Empty while the service still runs Terraform's placeholder image.
deployed-tag: ## Print the image tag live on the service
	@$(TF_INIT) >/dev/null
	@gcloud run services describe "$$($(TF_OUTPUT) service_name)" $(GCP_WHERE) \
		--format='value(spec.template.spec.containers[0].image)' \
		| sed -n "s|^$$($(TF_OUTPUT) image_repository):||p"

# The shared script, at the commit cd-publish pins the deploy workflow to.
WORKFLOWS_SHA = $(shell sed -n 's|.*container-apps-deploy\.yml@\([0-9a-f]\{40\}\).*|\1|p' .github/workflows/cd-publish.yml | head -n 1)
SMOKE_SH_URL = https://raw.githubusercontent.com/jay-withers/workflows/$(WORKFLOWS_SHA)/scripts/smoke-cloud-run.sh

# Not /healthz and /readyz: Cloud Run's front end may answer those itself.
smoke: ## Check IMAGE_TAG is live and ready (IMAGE_TAG required)
	@if [ -z "$(IMAGE_TAG_EXPLICIT)" ]; then \
		echo "error: pass the tag to check, e.g. make smoke IMAGE_TAG=v0.1.0" >&2; exit 1; fi
	@$(TF_INIT) >/dev/null
	@[ -n "$(WORKFLOWS_SHA)" ] || { echo "smoke: no container-apps-deploy.yml@<sha> pin in .github/workflows/cd-publish.yml" >&2; exit 1; }
	@script="$$(mktemp)"; trap 'rm -f "$$script"' EXIT; \
	curl -fsSL --retry 3 -o "$$script" "$(SMOKE_SH_URL)" || { echo "smoke: can't fetch $(SMOKE_SH_URL)" >&2; exit 1; }; \
	SMOKE_HEALTH_PATH=/health SMOKE_READY_PATH=/ready bash "$$script" $(IMAGE_TAG) \
		"$$($(TF_OUTPUT) project_id)" \
		"$$($(TF_OUTPUT) region)" \
		"$$($(TF_OUTPUT) image_repository)" \
		service:"$$($(TF_OUTPUT) service_name)"

# These read outputs, which need the state backend that `make init` leaves out.
url: ## Print the application's URL
	@$(TF_INIT) >/dev/null
	@$(TF_OUTPUT) app_url && echo

logs: ## Tail the deployed service's logs
	@$(TF_INIT) >/dev/null
	gcloud beta run services logs tail "$$($(TF_OUTPUT) service_name)" $(GCP_WHERE)

# `$(cat)` takes the value from the keyboard (end with Ctrl-D) without the newline,
# so it is never part of a command line.
secrets: ## Print the commands that set the passcode, the MCP token, Google sign-in and the New Relic key
	@$(TF_INIT) >/dev/null
	@project="$$($(TF_OUTPUT) project_id)" && \
	for name in APP-PASSCODE MCP-TOKEN GOOGLE-SIGN-IN OTLP-TOKEN; do \
		echo "printf %s \"\$$(cat)\" | gcloud secrets versions add $$name --project $$project --data-file=-"; \
	done

init: ## terraform init, without configuring the state backend
	terraform -chdir=$(TF_DIR) init -backend=false

fmt: ## terraform fmt -recursive
	terraform -chdir=$(TF_DIR) fmt -recursive

validate: init ## terraform init + validate (no credentials needed)
	terraform -chdir=$(TF_DIR) validate

plan: ## terraform init + plan
	$(TF_INIT)
	terraform -chdir=$(TF_DIR) plan -var-file=environments/$(ENV).tfvars

apply: ## terraform init + apply
	$(TF_INIT)
	terraform -chdir=$(TF_DIR) apply -var-file=environments/$(ENV).tfvars
