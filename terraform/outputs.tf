output "project_id" {
  description = "The observability project, for `gcloud`."
  value       = var.project_id
}

output "region" {
  description = "Region of the service."
  value       = var.region
}

output "image_repository" {
  description = "The app's image, untagged, as Cloud Run pulls it through the proxy."
  value       = local.image_repository
}

output "service_name" {
  description = "The Cloud Run service, which `make deploy` updates."
  value       = google_cloud_run_v2_service.this.name
}

output "app_url" {
  description = "The service's `run.app` URL."
  value       = google_cloud_run_v2_service.this.uri
}

output "base_url" {
  description = "Where people open the app, which `make deploy` tells it."
  value       = var.base_url
}

output "runtime_service_account_email" {
  description = "The account the app reads as: gcp-landingzone grants it the log view, metrics and Cloud Run."
  value       = google_service_account.runtime.email
}

output "otlp_endpoint" {
  description = "Where the app sends its traces and logs, which `make deploy` tells it."
  value       = var.otlp_endpoint
}
