variable "name" {
  description = "Name prefix for the load balancer's resources."
  type        = string
}

variable "account_id" {
  description = "The AWS account ID, for the log bucket's name and policy."
  type        = string
}

variable "vpc_id" {
  type = string
}

variable "subnet_ids" {
  description = "Public subnets, in two availability zones."
  type        = list(string)
}

variable "api_security_group_id" {
  description = "The agent API tasks' security group: the only place the load balancer sends to."
  type        = string
}

variable "api_port" {
  type    = number
  default = 8000
}

variable "domain_name" {
  description = "The API's public host name, such as api.relay.example.com."
  type        = string
}

variable "route53_zone_id" {
  description = "The Route 53 hosted zone that serves domain_name."
  type        = string
}

variable "idle_timeout_seconds" {
  description = "Keep idle connections this long; longer than MAX_TURN_SECONDS."
  type        = number
  default     = 120
}

variable "log_retention_days" {
  description = "How long the access logs are kept."
  type        = number
}
