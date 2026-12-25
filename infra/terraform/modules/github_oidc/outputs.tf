output "deploy_role_arn" {
  description = "For aws-actions/configure-aws-credentials `role-to-assume` in deploy.yml."
  value       = aws_iam_role.deploy.arn
}
