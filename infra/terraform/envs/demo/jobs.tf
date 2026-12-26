# Scheduled work (#47): the retention job every night as the owner role (`make retention`,
# #46) and the alarm metrics every 5 minutes as the API's role (design §13). Both run the
# app image as one-off Fargate tasks. A schedule names a task family without a revision, so
# it always runs the latest revision the deploy registered.

module "jobs" {
  source             = "../../modules/ecs_service"
  name               = "${local.name}-jobs"
  region             = var.region
  cluster_arn        = aws_ecs_cluster.this.arn
  image              = local.image
  command            = ["python", "-m", "relay_support_agents.db.retention"]
  create_service     = false
  subnet_ids         = module.network.public_subnet_ids
  security_group_ids = [aws_security_group.jobs.id]
  kms_key_arn        = aws_kms_key.app.arn
  log_retention_days = var.log_retention_days
  environment        = { LOG_LEVEL = lookup(local.app_settings, "LOG_LEVEL", "INFO") }
  # The deploy runs this task with `python -m relay_support_agents.db.deploy` (#48), which
  # migrates and gives relay_api and relay_mcp their passwords.
  secrets = {
    MIGRATION_DATABASE_URL = module.secrets.arns["MIGRATION_DATABASE_URL"]
    RELAY_API_DB_PASSWORD  = module.secrets.arns["RELAY_API_DB_PASSWORD"]
    RELAY_MCP_DB_PASSWORD  = module.secrets.arns["RELAY_MCP_DB_PASSWORD"]
  }
}

locals {
  family_arn = "arn:aws:ecs:${var.region}:${local.account_id}:task-definition"
  schedules = {
    retention = {
      expression = "cron(30 3 * * ? *)" # 03:30 UTC, after the nightly backup window
      family     = module.jobs.task_definition_family
      command    = null # the job task's own command
      groups     = [aws_security_group.jobs.id]
    }
    alarm-metrics = {
      expression = "rate(5 minutes)"
      family     = module.api.task_definition_family
      command    = ["python", "-m", "relay_support_agents.observability.alarm_metrics"]
      groups     = [aws_security_group.jobs.id]
    }
  }
}

resource "aws_iam_role" "events" {
  name = "${local.name}-schedules"
  assume_role_policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect    = "Allow"
      Principal = { Service = "events.amazonaws.com" }
      Action    = "sts:AssumeRole"
      Condition = { StringEquals = { "aws:SourceAccount" = local.account_id } }
    }]
  })
}

resource "aws_iam_role_policy" "events" {
  name = "run-scheduled-tasks"
  role = aws_iam_role.events.id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Effect = "Allow"
        Action = "ecs:RunTask"
        Resource = flatten([
          for schedule in local.schedules : [
            "${local.family_arn}/${schedule.family}",
            "${local.family_arn}/${schedule.family}:*",
          ]
        ])
        Condition = { ArnEquals = { "ecs:cluster" = aws_ecs_cluster.this.arn } }
      },
      {
        Effect = "Allow"
        Action = "iam:PassRole"
        Resource = [
          module.jobs.task_role_arn, module.jobs.execution_role_arn,
          module.api.task_role_arn, module.api.execution_role_arn,
        ]
        Condition = { StringEquals = { "iam:PassedToService" = "ecs-tasks.amazonaws.com" } }
      },
    ]
  })
}

resource "aws_cloudwatch_event_rule" "schedule" {
  for_each            = local.schedules
  name                = "${local.name}-${each.key}"
  description         = "Runs the ${each.key} task"
  schedule_expression = each.value.expression
}

resource "aws_cloudwatch_event_target" "schedule" {
  for_each = local.schedules
  rule     = aws_cloudwatch_event_rule.schedule[each.key].name
  arn      = aws_ecs_cluster.this.arn
  role_arn = aws_iam_role.events.arn
  input = each.value.command == null ? null : jsonencode({
    containerOverrides = [{ name = "app", command = each.value.command }]
  })

  ecs_target {
    task_definition_arn = "${local.family_arn}/${each.value.family}"
    launch_type         = "FARGATE"
    platform_version    = "LATEST"
    task_count          = 1
    network_configuration {
      subnets          = module.network.public_subnet_ids
      security_groups  = each.value.groups
      assign_public_ip = true
    }
  }
}
