mock_provider "google" {}

variables {
  environment = "dev"
  project_id  = "test-project"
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

run "the_app_is_told_which_project_to_read" {
  command = plan

  assert {
    condition = { for e in google_cloud_run_v2_service.this.template[0].containers[0].env : e.name => e.value } == {
      ENVIRONMENT = "dev"
      GCP_PROJECT = "test-project"
    }
    error_message = "without GCP_PROJECT the app would serve demo data"
  }
}

run "the_runtime_account_only_reads_the_passcode_and_the_mcp_token" {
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
    condition = (
      google_secret_manager_secret_iam_member.runtime.role == "roles/secretmanager.secretAccessor"
      && google_secret_manager_secret_iam_member.mcp_token.role == "roles/secretmanager.secretAccessor"
    )
    error_message = "the runtime account only reads the secrets"
  }
}
