variable "name" {
  description = "Name of the task family, its service, log group and roles."
  type        = string
}

variable "region" {
  type = string
}

variable "cluster_arn" {
  type = string
}

variable "image" {
  description = "The app image, repository and tag."
  type        = string
}

variable "command" {
  description = "Overrides the image's command; null keeps it (the agent API)."
  type        = list(string)
  default     = null
}

variable "cpu" {
  description = "CPU units: 256 is a quarter of a vCPU."
  type        = number
  default     = 256
}

variable "memory" {
  description = "Memory in MiB."
  type        = number
  default     = 512
}

variable "container_port" {
  description = "The port the container serves and is health-checked on; null for a job."
  type        = number
  default     = null
}

variable "environment" {
  description = "Plain settings, by environment variable name. Never secrets."
  type        = map(string)
  default     = {}
}

variable "secrets" {
  description = "Secrets Manager ARNs, by environment variable name."
  type        = map(string)
  default     = {}
}

variable "kms_key_arn" {
  description = "KMS key for the log group and the secrets."
  type        = string
}

variable "log_retention_days" {
  type = number
}

variable "subnet_ids" {
  type = list(string)
}

variable "security_group_ids" {
  type = list(string)
}

variable "assign_public_ip" {
  description = "Needed in public subnets without a NAT gateway, to reach ECR and model providers."
  type        = bool
  default     = true
}

variable "create_service" {
  description = "False for a job that runs on demand or on a schedule."
  type        = bool
  default     = true
}

variable "desired_count" {
  type    = number
  default = 1
}

variable "target_group_arn" {
  description = "The load balancer target group, for the agent API."
  type        = string
  default     = null
}

variable "service_registry_arn" {
  description = "The Cloud Map service, for the MCP server's internal name."
  type        = string
  default     = null
}
