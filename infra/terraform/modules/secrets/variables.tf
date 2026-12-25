variable "prefix" {
  description = "Secret name prefix, such as relay/demo."
  type        = string
}

variable "kms_key_arn" {
  description = "KMS key that encrypts the secrets."
  type        = string
}

variable "values" {
  description = "Secrets Terraform sets, by environment variable name."
  type        = map(string)
  sensitive   = true
}

variable "external" {
  description = "Secrets an operator sets after the first apply, by environment variable name."
  type        = set(string)
  default     = []
}
