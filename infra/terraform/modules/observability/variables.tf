variable "name" {
  description = "Name prefix for the trail, the alarms and the budget."
  type        = string
}

variable "region" {
  type = string
}

variable "account_id" {
  type = string
}

variable "kms_key_arn" {
  description = "KMS key for the topic, the trail, its bucket and its log group."
  type        = string
}

variable "log_retention_days" {
  type = number
}

variable "mcp_log_group_name" {
  description = "The MCP server's log group, which records refused requests."
  type        = string
}

variable "alert_email" {
  description = "Where alarms and budget alerts are emailed; null for none (the topic still gets them)."
  type        = string
  default     = null
  sensitive   = true # a person's address; keeps it out of plan output on public pull requests
}

variable "budget_alerts_usd" {
  description = "Monthly spend amounts that each send an alert (design §17.3)."
  type        = list(number)
  default     = [30, 60]
}
