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

# /mcp is off until it has a version. It exists all the same: reading a secret the account
# has no grant on is PermissionDenied, which /mcp would answer with a 503.
resource "google_secret_manager_secret" "mcp_token" {
  secret_id = "MCP-TOKEN"

  replication {
    user_managed {
      replicas {
        location = var.region
      }
    }
  }
}

resource "google_secret_manager_secret_iam_member" "mcp_token" {
  secret_id = google_secret_manager_secret.mcp_token.id
  role      = "roles/secretmanager.secretAccessor"
  member    = google_service_account.runtime.member
}
