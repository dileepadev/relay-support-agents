output "address" {
  description = "The database's private host name."
  value       = aws_db_instance.this.address
}

output "port" {
  value = aws_db_instance.this.port
}

output "database_name" {
  value = aws_db_instance.this.db_name
}

output "owner_url" {
  description = "The owner role's URL (migrations, seed, retention); TLS required."
  value       = "postgresql://${aws_db_instance.this.username}:${random_password.owner.result}@${aws_db_instance.this.address}:${aws_db_instance.this.port}/${aws_db_instance.this.db_name}?sslmode=require"
  sensitive   = true
}

output "identifier" {
  value = aws_db_instance.this.identifier
}

output "security_group_id" {
  value = aws_security_group.db.id
}
