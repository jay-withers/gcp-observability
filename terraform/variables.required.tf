variable "environment" {
  description = "Deployment environment."
  type        = string

  validation {
    condition     = contains(["dev", "stg", "prd"], var.environment)
    error_message = "environment must be one of: dev, stg, prd."
  }
}

variable "project_id" {
  description = "The observability project, created by gcp-landingzone: the app runs in it and reads its log view and metrics scope."
  type        = string
}
