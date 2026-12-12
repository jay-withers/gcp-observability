# syntax=docker/dockerfile:1@sha256:572cebbc2b15e6f84c077742952674889cb63cd5e9b80abdffcbe587b6f19183

# Keep both stages at the same version: the runtime copies the builder's venv,
# and a venv is bound to the exact Python minor version that created it.
FROM ghcr.io/jay-withers/dev-containers/python-app-builder:v0.25.69@sha256:3f8cf7937e5cb504e388f7d80d210a5a65752b9e1fcc03e01e79f034902c97ce AS builder

# Restated: hadolint can't see a WORKDIR set by the parent image.
WORKDIR /app

# Dependencies before source for the layer cache; --frozen never updates uv.lock.
COPY pyproject.toml uv.lock ./
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --frozen --no-install-project --no-dev --no-editable

COPY src ./src
# --no-editable: the runtime stage copies only the venv.
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --frozen --no-dev --no-editable

# Too big to commit, and a CDN would need the CSP opened. The Makefile reads the URL and hash from here.
# ADD makes the file 0600, unreadable by uid 10001, so a RUN sets the modes.
ADD --checksum=sha256:bf4a223524e40b77c304bec67e1222cf551f14880cf42c69dc046558e11c07b1 \
    https://cdn.jsdelivr.net/npm/echarts@5.6.0/dist/echarts.min.js /vendor/echarts.min.js
RUN chmod 0755 /vendor && chmod 0644 /vendor/echarts.min.js


FROM ghcr.io/jay-withers/dev-containers/python-app:v0.25.69@sha256:778693a505f615a179a13358bc7e5838f5a13fa34f9bf71b867f9546f357c0aa

# Links the package to this repo, which is what lets GITHUB_TOKEN push to it.
LABEL org.opencontainers.image.source="https://github.com/jay-withers/gcp-observability"

COPY --from=builder --chown=10001:10001 /app/.venv /app/.venv
COPY --from=builder /vendor /app/vendor
ENV VENDOR_DIR=/app/vendor

# Restated so this file alone says non-root; numeric for runAsNonRoot.
USER 10001

EXPOSE 8000

# /healthz, not /readyz: restarting the container doesn't fix a refused read.
HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 \
    CMD ["python", "-c", "import urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8000/healthz', timeout=3).status == 200 else 1)"]

# The only place the executable is named: Terraform sets `args`, never `command`.
ENTRYPOINT ["observability"]
CMD ["serve"]
