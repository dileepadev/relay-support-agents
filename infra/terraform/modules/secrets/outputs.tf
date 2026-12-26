output "arns" {
  description = "Each secret's ARN, by environment variable name."
  value       = { for name, secret in aws_secretsmanager_secret.this : name => secret.arn }
}
