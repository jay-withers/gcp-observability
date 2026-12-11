# gcp-landingzone grants this account its reads (the log view, metrics, Cloud Run):
# the pipeline has no project IAM to give them.
resource "google_service_account" "runtime" {
  account_id   = "observability-app"
  display_name = "observability runtime"
}
