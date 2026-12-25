variable "role_name" {
  type    = string
  default = "relay-support-agents-github-deploy"
}

variable "subjects" {
  description = "OIDC subjects that may assume the deploy role (Appendix F: main only)."
  type        = list(string)
  default     = ["repo:dileepadev/relay-support-agents:ref:refs/heads/main"]
}

variable "existing_provider_arn" {
  description = "The account's GitHub OIDC provider, if another stack already made it."
  type        = string
  default     = null
}

variable "region" {
  type = string
}

variable "account_id" {
  type = string
}

variable "ecr_repository_arn" {
  type = string
}

variable "cluster_arn" {
  type = string
}

variable "cluster_name" {
  type = string
}

variable "service_arns" {
  description = "The agent API and MCP server services."
  type        = list(string)
}

variable "job_task_family" {
  description = "The job task's family (migrations, seed), which deploys run."
  type        = string
}

variable "job_log_group_arn" {
  type = string
}

variable "passable_role_arns" {
  description = "The task and execution roles that new task revisions use."
  type        = list(string)
}
