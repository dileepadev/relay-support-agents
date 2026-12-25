# The app's secrets in Secrets Manager (#47, design §14.6), injected into the tasks as ECS
# secrets, never as plain environment variables. `values` are set by Terraform (generated
# keys, database URLs); `external` ones get a placeholder that an operator replaces once,
# such as a model provider's API key, and Terraform then leaves alone.

terraform {
  required_providers {
    aws = {
      source  = "hashicorp/aws"
      version = "~> 6.0"
    }
  }
}

locals {
  names = toset(concat(nonsensitive(keys(var.values)), tolist(var.external)))
}

resource "aws_secretsmanager_secret" "this" {
  # checkov:skip=CKV2_AWS_57: keys rotate by replacing them and redeploying; no rotation Lambda
  for_each   = local.names
  name       = "${var.prefix}/${each.key}"
  kms_key_id = var.kms_key_arn
  # Deleted at once on destroy, so the demo can be recreated under the same names.
  recovery_window_in_days = 0
}

resource "aws_secretsmanager_secret_version" "set" {
  for_each      = toset(nonsensitive(keys(var.values)))
  secret_id     = aws_secretsmanager_secret.this[each.key].id
  secret_string = var.values[each.key]
}

resource "aws_secretsmanager_secret_version" "external" {
  for_each      = var.external
  secret_id     = aws_secretsmanager_secret.this[each.key].id
  secret_string = "replace-me"
  lifecycle {
    ignore_changes = [secret_string]
  }
}
