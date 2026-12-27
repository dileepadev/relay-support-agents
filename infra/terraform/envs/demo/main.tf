# The demo deployment on AWS (#47, design §7.6): the agent API behind an HTTPS load
# balancer, the MCP server reachable only from the API, PostgreSQL in private subnets, and
# the job task for migrations and retention, all on Fargate in one VPC with no NAT gateway.

provider "aws" {
  region = var.region
  default_tags {
    tags = { Project = "relay-support-agents", Environment = var.environment }
  }
}

data "aws_caller_identity" "current" {}

locals {
  name       = "relay-${var.environment}"
  account_id = data.aws_caller_identity.current.account_id
  image      = "${aws_ecr_repository.app.repository_url}:${var.image_tag}"
  mcp_host   = "mcp.${aws_service_discovery_private_dns_namespace.internal.name}"
  api_port   = 8000
  mcp_port   = 8001

  # The app's plain settings default to .env.example's values, as in a local run, and
  # var.app_settings overrides them. Secrets, local-only values and the addresses set
  # below are left out; so are empty values.
  set_elsewhere = [
    "POSTGRES_PASSWORD", "POSTGRES_PORT", "DATABASE_URL", "MIGRATION_DATABASE_URL",
    "MCP_URL", "MCP_TOKEN_PRIVATE_KEY", "MCP_TOKEN_PUBLIC_KEY", "MCP_ALLOWED_HOSTS", "ANTHROPIC_API_KEY",
    "OPENAI_API_KEY", "OLLAMA_BASE_URL", "API_URL", "API_SESSION_KEY", "STAFF_ACCOUNTS",
    "WEB_ORIGINS", "LANGFUSE_PUBLIC_KEY", "LANGFUSE_SECRET_KEY", "LOCAL_API_DB_PASSWORD",
    "LOCAL_MCP_DB_PASSWORD",
  ]
  env_example = {
    for pair in regexall("(?m)^([A-Z][A-Z0-9_]*)=([^\\s#]*)", file("${path.root}/../../../../.env.example")) :
    pair[0] => pair[1] if pair[1] != "" && !contains(local.set_elsewhere, pair[0])
  }
  app_settings = merge(local.env_example, var.app_settings)
}

# One customer-managed key for the logs, secrets, database, trail, topic and images.
resource "aws_kms_key" "app" {
  description             = "Relay Support Agents ${var.environment}"
  enable_key_rotation     = true
  deletion_window_in_days = 7 # the shortest AWS allows, so a destroyed demo is gone in a week
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Sid       = "AccountAdministers"
        Effect    = "Allow"
        Principal = { AWS = "arn:aws:iam::${local.account_id}:root" }
        Action    = "kms:*"
        Resource  = "*"
      },
      {
        Sid       = "CloudWatchLogsEncrypts"
        Effect    = "Allow"
        Principal = { Service = "logs.${var.region}.amazonaws.com" }
        Action    = ["kms:Encrypt*", "kms:Decrypt*", "kms:ReEncrypt*", "kms:GenerateDataKey*", "kms:Describe*"]
        Resource  = "*"
        Condition = {
          ArnLike = { "kms:EncryptionContext:aws:logs:arn" = "arn:aws:logs:${var.region}:${local.account_id}:log-group:*" }
        }
      },
      {
        Sid       = "CloudTrailEncrypts"
        Effect    = "Allow"
        Principal = { Service = "cloudtrail.amazonaws.com" }
        Action    = ["kms:GenerateDataKey*", "kms:DescribeKey"]
        Resource  = "*"
        Condition = {
          StringLike = { "kms:EncryptionContext:aws:cloudtrail:arn" = "arn:aws:cloudtrail:*:${local.account_id}:trail/*" }
        }
      },
      {
        Sid       = "AlarmsAndBudgetsPublishToTheTopic"
        Effect    = "Allow"
        Principal = { Service = ["cloudwatch.amazonaws.com", "budgets.amazonaws.com"] }
        Action    = ["kms:Decrypt", "kms:GenerateDataKey*"]
        Resource  = "*"
        Condition = { StringEquals = { "aws:SourceAccount" = local.account_id } }
      },
    ]
  })
}

resource "aws_kms_alias" "app" {
  name          = "alias/${local.name}"
  target_key_id = aws_kms_key.app.key_id
}

module "network" {
  source             = "../../modules/network"
  name               = local.name
  zone_names         = coalescelist(var.availability_zones, ["${var.region}a", "${var.region}b"])
  kms_key_arn        = aws_kms_key.app.arn
  log_retention_days = var.log_retention_days
}

resource "aws_ecr_repository" "app" {
  name                 = "relay-support-agents"
  image_tag_mutability = "IMMUTABLE"
  force_delete         = true # `terraform destroy` removes the images with the demo
  image_scanning_configuration {
    scan_on_push = true
  }
  encryption_configuration {
    encryption_type = "KMS"
    kms_key         = aws_kms_key.app.arn
  }
}

resource "aws_ecr_lifecycle_policy" "app" {
  repository = aws_ecr_repository.app.name
  policy = jsonencode({
    rules = [{
      rulePriority = 1
      description  = "Keep the 20 newest images"
      selection    = { tagStatus = "any", countType = "imageCountMoreThan", countNumber = 20 }
      action       = { type = "expire" }
    }]
  })
}

resource "aws_ecs_cluster" "this" {
  # checkov:skip=CKV_AWS_65: Container Insights bills per metric; the alarms use the app's own metrics
  name = local.name
  setting {
    name  = "containerInsights"
    value = "disabled"
  }
}

# The MCP server's internal name: mcp.relay.internal, resolvable only inside the VPC.
resource "aws_service_discovery_private_dns_namespace" "internal" {
  name = "relay.internal"
  vpc  = module.network.vpc_id
}

resource "aws_service_discovery_service" "mcp" {
  name = "mcp"
  dns_config {
    namespace_id   = aws_service_discovery_private_dns_namespace.internal.id
    routing_policy = "MULTIVALUE"
    dns_records {
      type = "A"
      ttl  = 10
    }
  }
}

# Security groups: load balancer → API → MCP server; API, MCP server and jobs → database.
# Outbound HTTPS is for ECR, Secrets Manager, CloudWatch and the model providers.
resource "aws_security_group" "api" {
  name        = "${local.name}-api"
  description = "Agent API tasks: in from the load balancer only"
  vpc_id      = module.network.vpc_id
}

resource "aws_security_group" "mcp" {
  name        = "${local.name}-mcp"
  description = "MCP server tasks: in from the agent API only"
  vpc_id      = module.network.vpc_id
}

resource "aws_security_group" "jobs" {
  name        = "${local.name}-jobs"
  description = "Job tasks (migrations, retention, alarm metrics): nothing in"
  vpc_id      = module.network.vpc_id
}

resource "aws_vpc_security_group_ingress_rule" "api_from_alb" {
  security_group_id            = aws_security_group.api.id
  description                  = "From the load balancer"
  referenced_security_group_id = module.alb.security_group_id
  ip_protocol                  = "tcp"
  from_port                    = local.api_port
  to_port                      = local.api_port
}

resource "aws_vpc_security_group_ingress_rule" "mcp_from_api" {
  security_group_id            = aws_security_group.mcp.id
  description                  = "From the agent API"
  referenced_security_group_id = aws_security_group.api.id
  ip_protocol                  = "tcp"
  from_port                    = local.mcp_port
  to_port                      = local.mcp_port
}

resource "aws_vpc_security_group_egress_rule" "api_to_mcp" {
  security_group_id            = aws_security_group.api.id
  description                  = "To the MCP server"
  referenced_security_group_id = aws_security_group.mcp.id
  ip_protocol                  = "tcp"
  from_port                    = local.mcp_port
  to_port                      = local.mcp_port
}

resource "aws_vpc_security_group_egress_rule" "https_out" {
  for_each          = { api = aws_security_group.api.id, mcp = aws_security_group.mcp.id, jobs = aws_security_group.jobs.id }
  security_group_id = each.value
  description       = "HTTPS out: ECR, Secrets Manager, CloudWatch, model providers"
  cidr_ipv4         = "0.0.0.0/0"
  ip_protocol       = "tcp"
  from_port         = 443
  to_port           = 443
}

resource "aws_vpc_security_group_egress_rule" "to_db" {
  for_each                     = { api = aws_security_group.api.id, mcp = aws_security_group.mcp.id, jobs = aws_security_group.jobs.id }
  security_group_id            = each.value
  description                  = "PostgreSQL to the database"
  referenced_security_group_id = module.rds.security_group_id
  ip_protocol                  = "tcp"
  from_port                    = 5432
  to_port                      = 5432
}

module "alb" {
  source                = "../../modules/alb"
  name                  = local.name
  account_id            = local.account_id
  vpc_id                = module.network.vpc_id
  subnet_ids            = module.network.public_subnet_ids
  api_security_group_id = aws_security_group.api.id
  api_port              = local.api_port
  domain_name           = var.domain_name
  route53_zone_id       = var.route53_zone_id
  log_retention_days    = var.log_retention_days
}

module "rds" {
  source     = "../../modules/rds"
  name       = local.name
  vpc_id     = module.network.vpc_id
  subnet_ids = module.network.private_subnet_ids
  client_security_group_ids = {
    api  = aws_security_group.api.id
    mcp  = aws_security_group.mcp.id
    jobs = aws_security_group.jobs.id
  }
  kms_key_arn = aws_kms_key.app.arn
}

# The app's login users. The deploy's job task creates them with these passwords (#48).
resource "random_password" "db_user" {
  for_each = toset(["api", "mcp"])
  length   = 40
  special  = false
}

resource "random_password" "key" {
  for_each = toset(["API_SESSION_KEY"])
  length   = 64
  special  = false
}

# Agent tokens are ES256 (#155): the API signs them with the private key; the MCP server
# checks them with the public key and never gets the private one, so it can't mint a token.
resource "tls_private_key" "mcp_token" {
  algorithm   = "ECDSA"
  ecdsa_curve = "P256"
}

locals {
  db_host = "${module.rds.address}:${module.rds.port}/${module.rds.database_name}"
}

module "secrets" {
  source      = "../../modules/secrets"
  prefix      = "relay/${var.environment}"
  kms_key_arn = aws_kms_key.app.arn
  values = {
    MCP_TOKEN_PRIVATE_KEY  = tls_private_key.mcp_token.private_key_pem_pkcs8
    API_SESSION_KEY        = random_password.key["API_SESSION_KEY"].result
    API_DATABASE_URL       = "postgresql://relay_api:${random_password.db_user["api"].result}@${local.db_host}?sslmode=require"
    MCP_DATABASE_URL       = "postgresql://relay_mcp:${random_password.db_user["mcp"].result}@${local.db_host}?sslmode=require"
    MIGRATION_DATABASE_URL = module.rds.owner_url
    RELAY_API_DB_PASSWORD  = random_password.db_user["api"].result
    RELAY_MCP_DB_PASSWORD  = random_password.db_user["mcp"].result
  }
  # Set once after the first apply, in the console or with `aws secretsmanager put-secret-value`.
  external = toset(["ANTHROPIC_API_KEY", "OPENAI_API_KEY", "STAFF_ACCOUNTS"])
}

module "api" {
  source             = "../../modules/ecs_service"
  name               = "${local.name}-api"
  region             = var.region
  cluster_arn        = aws_ecs_cluster.this.arn
  image              = local.image
  container_port     = local.api_port
  cpu                = var.api_cpu
  memory             = var.api_memory
  desired_count      = var.api_desired_count
  subnet_ids         = module.network.public_subnet_ids
  security_group_ids = [aws_security_group.api.id]
  target_group_arn   = module.alb.target_group_arn
  kms_key_arn        = aws_kms_key.app.arn
  log_retention_days = var.log_retention_days
  environment = merge(local.app_settings, {
    API_URL     = "http://0.0.0.0:${local.api_port}"
    MCP_URL     = "http://${local.mcp_host}:${local.mcp_port}/mcp"
    HEALTH_PORT = tostring(local.api_port)
    WEB_ORIGINS = jsonencode(var.web_origins)
  })
  secrets = {
    DATABASE_URL          = module.secrets.arns["API_DATABASE_URL"]
    MCP_TOKEN_PRIVATE_KEY = module.secrets.arns["MCP_TOKEN_PRIVATE_KEY"]
    API_SESSION_KEY       = module.secrets.arns["API_SESSION_KEY"]
    ANTHROPIC_API_KEY     = module.secrets.arns["ANTHROPIC_API_KEY"]
    OPENAI_API_KEY        = module.secrets.arns["OPENAI_API_KEY"]
    STAFF_ACCOUNTS        = module.secrets.arns["STAFF_ACCOUNTS"]
  }
}

module "mcp" {
  source               = "../../modules/ecs_service"
  name                 = "${local.name}-mcp"
  region               = var.region
  cluster_arn          = aws_ecs_cluster.this.arn
  image                = local.image
  command              = ["python", "-m", "relay_support_agents.mcp_server"]
  container_port       = local.mcp_port
  cpu                  = var.mcp_cpu
  memory               = var.mcp_memory
  desired_count        = var.mcp_desired_count
  subnet_ids           = module.network.public_subnet_ids
  security_group_ids   = [aws_security_group.mcp.id]
  service_registry_arn = aws_service_discovery_service.mcp.arn
  kms_key_arn          = aws_kms_key.app.arn
  log_retention_days   = var.log_retention_days
  environment = merge(local.app_settings, {
    MCP_URL              = "http://0.0.0.0:${local.mcp_port}/mcp"
    MCP_ALLOWED_HOSTS    = jsonencode([local.mcp_host])
    HEALTH_PORT          = tostring(local.mcp_port)
    MCP_TOKEN_PUBLIC_KEY = tls_private_key.mcp_token.public_key_pem # public: not a secret
  })
  secrets = {
    DATABASE_URL = module.secrets.arns["MCP_DATABASE_URL"]
  }
}

module "github_oidc" {
  source                = "../../modules/github_oidc"
  subjects              = var.github_subjects
  existing_provider_arn = "arn:aws:iam::${local.account_id}:oidc-provider/token.actions.githubusercontent.com" # made by bootstrap/
  region                = var.region
  account_id            = local.account_id
  ecr_repository_arn    = aws_ecr_repository.app.arn
  cluster_arn           = aws_ecs_cluster.this.arn
  cluster_name          = aws_ecs_cluster.this.name
  service_arns          = [module.api.service_arn, module.mcp.service_arn]
  job_task_family       = module.jobs.task_definition_family
  job_log_group_arn     = "arn:aws:logs:${var.region}:${local.account_id}:log-group:${module.jobs.log_group_name}"
  passable_role_arns = [
    module.api.task_role_arn, module.api.execution_role_arn,
    module.mcp.task_role_arn, module.mcp.execution_role_arn,
    module.jobs.task_role_arn, module.jobs.execution_role_arn,
  ]
}

module "observability" {
  source             = "../../modules/observability"
  name               = local.name
  region             = var.region
  account_id         = local.account_id
  kms_key_arn        = aws_kms_key.app.arn
  log_retention_days = var.log_retention_days
  mcp_log_group_name = module.mcp.log_group_name
  alert_email        = var.alert_email
  budget_alerts_usd  = var.budget_alerts_usd
}
