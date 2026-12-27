output "service_name" {
  value = var.create_service ? aws_ecs_service.this[0].name : null
}

output "service_arn" {
  value = var.create_service ? aws_ecs_service.this[0].id : null
}

output "task_definition_arn" {
  value = aws_ecs_task_definition.this.arn
}

output "task_definition_family" {
  value = aws_ecs_task_definition.this.family
}

output "log_group_name" {
  value = aws_cloudwatch_log_group.this.name
}

output "execution_role_arn" {
  value = aws_iam_role.execution.arn
}

output "task_role_arn" {
  value = aws_iam_role.task.arn
}

output "secret_names" {
  description = "The environment variables the task reads from Secrets Manager."
  value       = sort(keys(var.secrets))
}
