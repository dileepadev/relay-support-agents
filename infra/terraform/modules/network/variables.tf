variable "name" {
  description = "Name prefix for the VPC's resources."
  type        = string
}

variable "cidr_block" {
  description = "The VPC's address range; each subnet takes a /24 of it."
  type        = string
  default     = "10.40.0.0/16"
}

variable "zone_names" {
  description = "The two Availability Zones for the subnets, such as [\"us-east-1a\", \"us-east-1b\"]."
  type        = list(string)

  validation {
    condition     = length(var.zone_names) == 2
    error_message = "Give exactly two zone names."
  }
}

variable "kms_key_arn" {
  description = "KMS key that encrypts the flow log group."
  type        = string
}

variable "log_retention_days" {
  description = "How long CloudWatch keeps the rejected-traffic flow logs."
  type        = number
}
