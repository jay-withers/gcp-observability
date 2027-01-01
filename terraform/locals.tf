locals {
  # dev-containers' placeholder answers 200 on every path on `$PORT`. `make deploy`
  # owns the image after the first apply.
  placeholder_image = "${var.image_proxy}/jay-withers/dev-containers/placeholder:latest"
  image_repository  = "${var.image_proxy}/jay-withers/gcp-observability/observability"

  port = 8000

  # IMAGE_TAG is set by `make deploy`: the placeholder has no release tag.
  common_env = {
    ENVIRONMENT   = var.environment
    GCP_PROJECT   = var.project_id
    BASE_URL      = var.base_url
    OTLP_ENDPOINT = var.otlp_endpoint
  }
}
