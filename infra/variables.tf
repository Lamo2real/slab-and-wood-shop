variable "env" {
  description = "Environment. Part of every name."
  type        = string
  default     = "prod"

  validation {
    condition     = can(regex("^[a-z][a-z0-9]{1,9}$", var.env))
    error_message = "env must be 2 to 10 lower-case letters or digits."
  }
}

variable "alert_email" {
  description = "Address that gets the alarms. Empty: no subscription is made."
  type        = string
  default     = ""
  sensitive   = true
}

variable "package_path" {
  description = "The zip made by tools/build_zip.py."
  type        = string
  default     = "../build/app.zip"
}

variable "domain" {
  description = "Bare domain, for example example.se. Empty: the CloudFront addresses are used."
  type        = string
  default     = ""

  validation {
    condition     = var.domain == "" || can(regex("^([a-z0-9]([a-z0-9-]*[a-z0-9])?\\.)+[a-z]{2,}$", var.domain))
    error_message = "domain must be a bare lower-case domain, without https:// and without a slash."
  }
}

variable "zone_id" {
  description = "Route 53 zone of the domain. Empty: the DNS records are added by hand."
  type        = string
  default     = ""
}

variable "domain_live" {
  description = "Attach the domain. Set it only when the certificate is issued."
  type        = bool
  default     = false
}

variable "launch_approved" {
  description = "The owner has approved the launch. Until then the shop cannot be opened."
  type        = bool
  default     = false
}

variable "search_visible" {
  description = "Let search engines show the shop."
  type        = bool
  default     = false
}

locals {
  name    = "slabwood-${var.env}"
  region  = "eu-north-1"
  account = "552687213402"

  # Secrets live below this path in Parameter Store. Terraform never reads or writes them,
  # because everything Terraform knows ends up in its state file.
  ssm_prefix = "/slabwood/${var.env}"
}
