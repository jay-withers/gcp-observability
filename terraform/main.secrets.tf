# A container only: no secret value goes through Terraform or its state.
resource "google_secret_manager_secret" "passcode" {
  secret_id = "APP-PASSCODE"

  # Pinned: the organisation's location policy refuses automatic replication.
  replication {
    user_managed {
      replicas {
        location = var.region
      }
    }
  }
}

resource "google_secret_manager_secret_iam_member" "runtime" {
  secret_id = google_secret_manager_secret.passcode.id
  role      = "roles/secretmanager.secretAccessor"
  member    = google_service_account.runtime.member
}
