mock_provider "google" {}

variables {
  environment = "dev"
  project_id  = "test-project"
  base_url    = "https://observability.example.com"
}

# gcp-landingzone grants the app's reads to this account by name.
run "the_app_runs_as_the_account_the_landing_zone_grants" {
  command = plan

  assert {
    condition     = google_service_account.runtime.account_id == "observability-app"
    error_message = "gcp-landingzone grants observability-app"
  }
}

run "the_service_scales_to_zero_in_europe_west1" {
  command = plan

  assert {
    condition     = google_cloud_run_v2_service.this.location == "europe-west1"
    error_message = "org policy allows nothing outside europe-west1"
  }
  assert {
    condition = (
      google_cloud_run_v2_service.this.template[0].scaling[0].min_instance_count == 0
      && google_cloud_run_v2_service.this.template[0].scaling[0].max_instance_count == 1
    )
    error_message = "the service must scale to zero and stop at one instance"
  }
}

run "the_app_is_told_which_project_to_read_and_its_own_address" {
  command = plan

  assert {
    condition = { for e in google_cloud_run_v2_service.this.template[0].containers[0].env : e.name => e.value } == {
      ENVIRONMENT = "dev"
      GCP_PROJECT = "test-project"
      BASE_URL    = "https://observability.example.com"
    }
    error_message = "without GCP_PROJECT the app would serve demo data, and without BASE_URL hide Google sign-in"
  }
  assert {
    condition     = output.base_url == "https://observability.example.com"
    error_message = "make deploy sets BASE_URL from this output"
  }
}

run "the_base_url_is_an_https_origin" {
  command = plan

  variables {
    base_url = "https://observability.example.com/"
  }

  expect_failures = [var.base_url]
}

run "the_previous_release_can_still_be_deployed" {
  command = plan

  variables {
    otlp_endpoint = "https://otlp.example.com/otlp"
  }

  assert {
    condition     = output.otlp_endpoint == "https://otlp.example.com/otlp"
    error_message = "v0.7.0's make deploy reads this output"
  }
}

run "the_key_is_never_sent_in_the_clear" {
  command = plan

  variables {
    otlp_endpoint = "http://otlp.example.com"
  }

  expect_failures = [var.otlp_endpoint]
}

run "the_runtime_account_only_reads_its_secrets" {
  command = plan

  assert {
    condition     = google_secret_manager_secret.passcode.secret_id == "APP-PASSCODE"
    error_message = "the app reads APP-PASSCODE"
  }
  assert {
    condition     = google_secret_manager_secret.mcp_token.secret_id == "MCP-TOKEN"
    error_message = "/mcp reads MCP-TOKEN"
  }
  assert {
    condition     = google_secret_manager_secret.google_sign_in.secret_id == "GOOGLE-SIGN-IN"
    error_message = "Google sign-in reads GOOGLE-SIGN-IN"
  }
  assert {
    condition     = google_secret_manager_secret.sentry_dsn.secret_id == "SENTRY-DSN"
    error_message = "errors are sent with SENTRY-DSN"
  }
  assert {
    condition     = google_secret_manager_secret.otlp_token.secret_id == "OTLP-TOKEN"
    error_message = "v0.7.0 reads OTLP-TOKEN"
  }
  assert {
    condition = (
      google_secret_manager_secret_iam_member.runtime.role == "roles/secretmanager.secretAccessor"
      && google_secret_manager_secret_iam_member.mcp_token.role == "roles/secretmanager.secretAccessor"
      && google_secret_manager_secret_iam_member.google_sign_in.role == "roles/secretmanager.secretAccessor"
      && google_secret_manager_secret_iam_member.sentry_dsn.role == "roles/secretmanager.secretAccessor"
      && google_secret_manager_secret_iam_member.otlp_token.role == "roles/secretmanager.secretAccessor"
    )
    error_message = "the runtime account only reads the secrets"
  }
}
