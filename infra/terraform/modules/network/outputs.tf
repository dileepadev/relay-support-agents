output "vpc_id" {
  value = aws_vpc.this.id
}

output "public_subnet_ids" {
  description = "For the load balancer and the Fargate tasks."
  value       = aws_subnet.public[*].id
}

output "private_subnet_ids" {
  description = "For the database only."
  value       = aws_subnet.private[*].id
}
