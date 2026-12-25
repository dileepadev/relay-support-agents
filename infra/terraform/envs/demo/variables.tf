variable "region" {
  type    = string
  default = "us-east-1"
}

variable "availability_zones" {
  description = "Two zone names for the subnets; empty means the region's \"a\" and \"b\" zones."
  type        = list(string)
  default     = []

  validation {
    condition     = length(var.availability_zones) == 0 || length(var.availability_zones) == 2
    error_message = "Give two zone names, or none for the region's \"a\" and \"b\" zones."
  }
}

variable "environment" {
  description = "Names every resource: relay-[environment]-..."
  type        = string
  default     = "demo"
}

variable "domain_name" {
  description = "The API's public host name, such as api.relay.example.com."
  type        = string
}

variable "route53_zone_id" {
  description = "The Route 53 hosted zone for domain_name (certificate validation and alias)."
  type        = string
}

variable "image_tag" {
  description = "The app image tag for the first task revisions; later deploys register their own."
  type        = string
  default     = "initial"
}

variable "app_settings" {
  description = "Plain settings (no secrets) that override .env.example's values, such as LLM_MODE."
  type        = map(string)
  default     = {}
}

variable "web_origins" {
  description = "Browser origins allowed to call the API: the web app's address on Vercel."
  type        = list(string)
}

variable "alert_email" {
  description = "Where alarms and budget alerts are emailed (confirm the subscription email)."
  type        = string
  default     = null
}

variable "budget_alerts_usd" {
  description = "Monthly AWS spend amounts that each send an alert (design §17.3)."
  type        = list(number)
  default     = [30, 60]
}

variable "log_retention_days" {
  description = "How long logs, the trail and access logs are kept."
  type        = number
  default     = 365
}

variable "github_subjects" {
  description = "GitHub OIDC subjects allowed to deploy (Appendix F: main only)."
  type        = list(string)
  default     = ["repo:dileepadev/relay-support-agents:ref:refs/heads/main"]
}

variable "existing_github_oidc_provider_arn" {
  description = "The account's GitHub OIDC provider, if one exists already; null creates it."
  type        = string
  default     = null
}

variable "api_cpu" {
  type    = number
  default = 256
}

variable "api_memory" {
  type    = number
  default = 512
}

variable "api_desired_count" {
  type    = number
  default = 1
}

variable "mcp_cpu" {
  type    = number
  default = 256
}

variable "mcp_memory" {
  type    = number
  default = 512
}

variable "mcp_desired_count" {
  type    = number
  default = 1
}
