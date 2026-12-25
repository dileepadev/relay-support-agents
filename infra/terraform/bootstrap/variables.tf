variable "region" {
  description = "AWS region for the state bucket; use the same one as envs/demo."
  type        = string
  default     = "us-east-1"
}

variable "github_repository" {
  description = "The repository whose workflows may plan and apply, as owner/name."
  type        = string
  default     = "dileepadev/relay-support-agents"
}

variable "github_environment" {
  description = "The GitHub Environment, with required approval, whose jobs may apply."
  type        = string
  default     = "demo"
}
