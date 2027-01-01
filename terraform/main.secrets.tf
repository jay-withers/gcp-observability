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

# The sign-in page shows only the passcode until this has a version.
resource "google_secret_manager_secret" "google_sign_in" {
  secret_id = "GOOGLE-SIGN-IN"

  replication {
    user_managed {
      replicas {
        location = var.region
      }
    }
  }
}

resource "google_secret_manager_secret_iam_member" "google_sign_in" {
  secret_id = google_secret_manager_secret.google_sign_in.id
  role      = "roles/secretmanager.secretAccessor"
  member    = google_service_account.runtime.member
}

# No errors are sent to Sentry until this has a version.
resource "google_secret_manager_secret" "sentry_dsn" {
  secret_id = "SENTRY-DSN"

  replication {
    user_managed {
      replicas {
        location = var.region
      }
    }
  }
}

resource "google_secret_manager_secret_iam_member" "sentry_dsn" {
  secret_id = google_secret_manager_secret.sentry_dsn.id
  role      = "roles/secretmanager.secretAccessor"
  member    = google_service_account.runtime.member
}

# Unused. Goes, with the `otlp_endpoint` variable and output, once v0.7.0 is no longer a
# rollback target.
resource "google_secret_manager_secret" "otlp_token" {
  secret_id = "OTLP-TOKEN"

  replication {
    user_managed {
      replicas {
        location = var.region
      }
    }
  }
}

resource "google_secret_manager_secret_iam_member" "otlp_token" {
  secret_id = google_secret_manager_secret.otlp_token.id
  role      = "roles/secretmanager.secretAccessor"
  member    = google_service_account.runtime.member
}
