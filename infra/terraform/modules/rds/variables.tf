variable "name" {
  description = "Name for the database instance and its resources."
  type        = string
}

variable "vpc_id" {
  type = string
}

variable "subnet_ids" {
  description = "Private subnets, in two availability zones."
  type        = list(string)
}

variable "client_security_group_ids" {
  description = "Security groups that may connect, by a name used in the rule's description."
  type        = map(string)
}

variable "kms_key_arn" {
  description = "KMS key that encrypts the storage and its backups."
  type        = string
}

variable "database_name" {
  type    = string
  default = "relay_support_agents"
}

variable "engine_version" {
  description = "PostgreSQL major version; AWS applies minor versions."
  type        = string
  default     = "16"
}

variable "instance_class" {
  type    = string
  default = "db.t4g.micro"
}

variable "allocated_storage_gb" {
  type    = number
  default = 20
}

variable "backup_retention_days" {
  type    = number
  default = 7
}

variable "skip_final_snapshot" {
  description = "Skip the snapshot on destroy, so `terraform destroy` leaves nothing behind."
  type        = bool
  default     = true
}
