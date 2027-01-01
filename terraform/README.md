# terraform

The Cloud Run service, the account it runs as (`observability-app`), and the
passcode, MCP token, Google sign-in and Sentry DSN secrets. The account's reads of the log
view, metrics and Cloud Run are granted in gcp-landingzone: this pipeline has no
project IAM.

<!-- BEGIN_TF_DOCS -->
## Requirements

| Name | Version |
| ---- | ------- |
| <a name="requirement_terraform"></a> [terraform](#requirement\_terraform) | >= 1.9 |
| <a name="requirement_google"></a> [google](#requirement\_google) | ~> 8.0 |

## Providers

| Name | Version |
| ---- | ------- |
| <a name="provider_google"></a> [google](#provider\_google) | 8.12.0 |

## Modules

No modules.

## Resources

| Name | Type |
| ---- | ---- |
| [google_cloud_run_v2_service.this](https://registry.terraform.io/providers/hashicorp/google/latest/docs/resources/cloud_run_v2_service) | resource |
| [google_cloud_run_v2_service_iam_member.public](https://registry.terraform.io/providers/hashicorp/google/latest/docs/resources/cloud_run_v2_service_iam_member) | resource |
| [google_secret_manager_secret.google_sign_in](https://registry.terraform.io/providers/hashicorp/google/latest/docs/resources/secret_manager_secret) | resource |
| [google_secret_manager_secret.mcp_token](https://registry.terraform.io/providers/hashicorp/google/latest/docs/resources/secret_manager_secret) | resource |
| [google_secret_manager_secret.otlp_token](https://registry.terraform.io/providers/hashicorp/google/latest/docs/resources/secret_manager_secret) | resource |
| [google_secret_manager_secret.passcode](https://registry.terraform.io/providers/hashicorp/google/latest/docs/resources/secret_manager_secret) | resource |
| [google_secret_manager_secret.sentry_dsn](https://registry.terraform.io/providers/hashicorp/google/latest/docs/resources/secret_manager_secret) | resource |
| [google_secret_manager_secret_iam_member.google_sign_in](https://registry.terraform.io/providers/hashicorp/google/latest/docs/resources/secret_manager_secret_iam_member) | resource |
| [google_secret_manager_secret_iam_member.mcp_token](https://registry.terraform.io/providers/hashicorp/google/latest/docs/resources/secret_manager_secret_iam_member) | resource |
| [google_secret_manager_secret_iam_member.otlp_token](https://registry.terraform.io/providers/hashicorp/google/latest/docs/resources/secret_manager_secret_iam_member) | resource |
| [google_secret_manager_secret_iam_member.runtime](https://registry.terraform.io/providers/hashicorp/google/latest/docs/resources/secret_manager_secret_iam_member) | resource |
| [google_secret_manager_secret_iam_member.sentry_dsn](https://registry.terraform.io/providers/hashicorp/google/latest/docs/resources/secret_manager_secret_iam_member) | resource |
| [google_service_account.runtime](https://registry.terraform.io/providers/hashicorp/google/latest/docs/resources/service_account) | resource |

## Inputs

| Name | Description | Type | Default | Required |
| ---- | ----------- | ---- | ------- | :------: |
| <a name="input_base_url"></a> [base\_url](#input\_base\_url) | Where people open the app: Google sign-in returns to a path under it. | `string` | n/a | yes |
| <a name="input_environment"></a> [environment](#input\_environment) | Deployment environment. | `string` | n/a | yes |
| <a name="input_image_proxy"></a> [image\_proxy](#input\_image\_proxy) | gcp-landingzone's Artifact Registry proxy of ghcr.io: Cloud Run can't pull from ghcr.io itself. | `string` | `"europe-west1-docker.pkg.dev/jaywithers-platform/ghcr"` | no |
| <a name="input_otlp_endpoint"></a> [otlp\_endpoint](#input\_otlp\_endpoint) | Where the app sends its traces and logs over OTLP/HTTP, with the secret OTLP-TOKEN as the key. Empty sends none. | `string` | `""` | no |
| <a name="input_project_id"></a> [project\_id](#input\_project\_id) | The observability project, created by gcp-landingzone: the app runs in it and reads its log view and metrics scope. | `string` | n/a | yes |
| <a name="input_region"></a> [region](#input\_region) | Region of everything. | `string` | `"europe-west1"` | no |

## Outputs

| Name | Description |
| ---- | ----------- |
| <a name="output_app_url"></a> [app\_url](#output\_app\_url) | The service's `run.app` URL. |
| <a name="output_base_url"></a> [base\_url](#output\_base\_url) | Where people open the app, which `make deploy` tells it. |
| <a name="output_image_repository"></a> [image\_repository](#output\_image\_repository) | The app's image, untagged, as Cloud Run pulls it through the proxy. |
| <a name="output_otlp_endpoint"></a> [otlp\_endpoint](#output\_otlp\_endpoint) | Where the app sends its traces and logs, which `make deploy` tells it. |
| <a name="output_project_id"></a> [project\_id](#output\_project\_id) | The observability project, for `gcloud`. |
| <a name="output_region"></a> [region](#output\_region) | Region of the service. |
| <a name="output_runtime_service_account_email"></a> [runtime\_service\_account\_email](#output\_runtime\_service\_account\_email) | The account the app reads as: gcp-landingzone grants it the log view, metrics and Cloud Run. |
| <a name="output_service_name"></a> [service\_name](#output\_service\_name) | The Cloud Run service, which `make deploy` updates. |
<!-- END_TF_DOCS -->
