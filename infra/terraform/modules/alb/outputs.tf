output "url" {
  description = "The API's HTTPS address."
  value       = "https://${var.domain_name}"
}

output "security_group_id" {
  value = aws_security_group.alb.id
}

output "target_group_arn" {
  value = aws_lb_target_group.api.arn
}

output "arn_suffix" {
  description = "For CloudWatch metrics of the load balancer."
  value       = aws_lb.this.arn_suffix
}

output "target_group_arn_suffix" {
  value = aws_lb_target_group.api.arn_suffix
}
