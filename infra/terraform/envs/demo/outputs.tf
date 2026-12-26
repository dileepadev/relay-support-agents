output "api_url" {
  description = "The API's HTTPS address; the web app's NEXT_PUBLIC API setting points here."
  value       = module.alb.url
}

output "ecr_repository_url" {
  value = aws_ecr_repository.app.repository_url
}

output "cluster_name" {
  value = aws_ecs_cluster.this.name
}

output "services" {
  value = { api = module.api.service_name, mcp = module.mcp.service_name }
}

output "job_task_family" {
  description = "Run migrations or the seed with this family and a command override."
  value       = module.jobs.task_definition_family
}

output "job_network" {
  description = "Subnets and security group for a one-off job task."
  value = {
    subnets         = module.network.public_subnet_ids
    security_groups = [aws_security_group.jobs.id]
  }
}

output "deploy_role_arn" {
  description = "role-to-assume for the deploy workflow."
  value       = module.github_oidc.deploy_role_arn
}

output "alerts_topic_arn" {
  value = module.observability.alerts_topic_arn
}

output "secrets_to_set" {
  description = "Set these once after the first apply; they start as a placeholder."
  value       = ["relay/${var.environment}/ANTHROPIC_API_KEY", "relay/${var.environment}/OPENAI_API_KEY", "relay/${var.environment}/STAFF_ACCOUNTS"]
}
