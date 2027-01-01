variable "region" {
  description = "Region of everything."
  type        = string
  default     = "europe-west1"
}

variable "image_proxy" {
  description = "gcp-landingzone's Artifact Registry proxy of ghcr.io: Cloud Run can't pull from ghcr.io itself."
  type        = string
  default     = "europe-west1-docker.pkg.dev/jaywithers-platform/ghcr"
}

variable "otlp_endpoint" {
  description = "Where the app sends its traces and logs over OTLP/HTTP, with the secret OTLP-TOKEN as the key. Empty sends none."
  type        = string
  default     = ""

  validation {
    condition     = can(regex("^(https://[A-Za-z0-9./_-]+)?$", var.otlp_endpoint))
    error_message = "otlp_endpoint must be empty or an https:// URL: the key is sent to it."
  }
}
