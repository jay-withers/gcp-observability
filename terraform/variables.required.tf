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

variable "base_url" {
  description = "Where people open the app: Google sign-in returns to a path under it."
  type        = string

  validation {
    condition     = can(regex("^https://[^/]+$", var.base_url))
    error_message = "base_url must be https:// and a host, with no path or trailing slash."
  }
}
