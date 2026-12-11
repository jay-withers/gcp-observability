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
