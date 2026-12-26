# Audit trail, alarms and budget alerts (#47, design §13, §14.6 and §17.3).
#
# - CloudTrail records every API call in the account to an encrypted bucket and to
#   CloudWatch Logs.
# - The four alarms of design §13 read the metrics the alarm-metrics task logs every
#   5 minutes (`observability/alarm_metrics.py`), plus refused MCP requests from the
#   MCP server's log.
# - AWS Budgets warns at each amount in `budget_alerts_usd`.
# Alarms and budget alerts go to one SNS topic, with an optional email subscription.

terraform {
  required_providers {
    aws = {
      source  = "hashicorp/aws"
      version = "~> 6.0"
    }
  }
}

locals {
  namespace = "RelaySupportAgents"
  period    = 300
  trail_arn = "arn:aws:cloudtrail:${var.region}:${var.account_id}:trail/${var.name}"
}

resource "aws_sns_topic" "alerts" {
  name              = "${var.name}-alerts"
  kms_master_key_id = var.kms_key_arn
}

resource "aws_sns_topic_policy" "alerts" {
  arn = aws_sns_topic.alerts.arn
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Sid       = "AlarmsAndBudgetsPublish"
      Effect    = "Allow"
      Principal = { Service = ["cloudwatch.amazonaws.com", "budgets.amazonaws.com"] }
      Action    = "sns:Publish"
      Resource  = aws_sns_topic.alerts.arn
      Condition = { StringEquals = { "aws:SourceAccount" = var.account_id } }
    }]
  })
}

resource "aws_sns_topic_subscription" "email" {
  count     = nonsensitive(var.alert_email == null) ? 0 : 1 # whether one is set isn't secret
  topic_arn = aws_sns_topic.alerts.arn
  protocol  = "email"
  endpoint  = var.alert_email
}

# Refused MCP requests (a bad or expired token, or a missing scope) are security events.
resource "aws_cloudwatch_log_metric_filter" "mcp_refused" {
  name           = "${var.name}-mcp-refused"
  log_group_name = var.mcp_log_group_name
  pattern        = "{ $.message = \"mcp request refused\" }"
  metric_transformation {
    name      = "McpRequestsRefused"
    namespace = local.namespace
    value     = "1"
  }
}

resource "aws_cloudwatch_metric_alarm" "security_event" {
  alarm_name          = "${var.name}-security-event"
  alarm_description   = "A refused MCP request, a refused handoff or a likely prompt injection (design §13)"
  comparison_operator = "GreaterThanThreshold"
  threshold           = 0
  # Two periods so DIFF has a previous point; one breaching period raises the alarm.
  evaluation_periods  = 2
  datapoints_to_alarm = 1
  treat_missing_data  = "notBreaching"
  alarm_actions       = [aws_sns_topic.alerts.arn]
  ok_actions          = [aws_sns_topic.alerts.arn]

  metric_query {
    id          = "events"
    expression  = "FILL(refused, 0) + FILL(IF(DIFF(total) > 0, DIFF(total), 0), 0)"
    label       = "Security events"
    return_data = true
  }
  metric_query {
    id = "refused"
    metric {
      namespace   = local.namespace
      metric_name = "McpRequestsRefused"
      period      = local.period
      stat        = "Sum"
    }
  }
  metric_query {
    id = "total"
    metric {
      namespace   = local.namespace
      metric_name = "SecurityEventsTotal"
      period      = local.period
      stat        = "Maximum"
    }
  }
}

resource "aws_cloudwatch_metric_alarm" "approval_queue" {
  alarm_name          = "${var.name}-approval-queue"
  alarm_description   = "An approval has waited 30 minutes or more (design §13)"
  namespace           = local.namespace
  metric_name         = "OldestPendingApprovalMinutes"
  statistic           = "Maximum"
  period              = local.period
  evaluation_periods  = 1
  comparison_operator = "GreaterThanOrEqualToThreshold"
  threshold           = 30
  treat_missing_data  = "notBreaching"
  alarm_actions       = [aws_sns_topic.alerts.arn]
  ok_actions          = [aws_sns_topic.alerts.arn]
}

resource "aws_cloudwatch_metric_alarm" "tool_errors" {
  alarm_name          = "${var.name}-tool-errors"
  alarm_description   = "Tool error rate above 5% for 10 minutes (design §13)"
  comparison_operator = "GreaterThanThreshold"
  threshold           = 5
  evaluation_periods  = 2
  datapoints_to_alarm = 2
  treat_missing_data  = "notBreaching"
  alarm_actions       = [aws_sns_topic.alerts.arn]
  ok_actions          = [aws_sns_topic.alerts.arn]

  metric_query {
    id          = "rate"
    expression  = "IF(calls > 0, 100 * errors / calls, 0)"
    label       = "Tool error rate (%)"
    return_data = true
  }
  metric_query {
    id = "errors"
    metric {
      namespace   = local.namespace
      metric_name = "ToolErrors"
      period      = local.period
      stat        = "Sum"
    }
  }
  metric_query {
    id = "calls"
    metric {
      namespace   = local.namespace
      metric_name = "ToolCalls"
      period      = local.period
      stat        = "Sum"
    }
  }
}

resource "aws_cloudwatch_metric_alarm" "daily_cost" {
  alarm_name          = "${var.name}-daily-cost"
  alarm_description   = "Today's model spend has reached 80% of DAILY_BUDGET_USD (design §13)"
  namespace           = local.namespace
  metric_name         = "DailySpendPercentOfCap"
  statistic           = "Maximum"
  period              = local.period
  evaluation_periods  = 1
  comparison_operator = "GreaterThanOrEqualToThreshold"
  threshold           = 80
  treat_missing_data  = "notBreaching"
  alarm_actions       = [aws_sns_topic.alerts.arn]
  ok_actions          = [aws_sns_topic.alerts.arn]
}

resource "aws_budgets_budget" "monthly" {
  name         = "${var.name}-monthly"
  budget_type  = "COST"
  limit_amount = tostring(max(var.budget_alerts_usd...))
  limit_unit   = "USD"
  time_unit    = "MONTHLY"

  dynamic "notification" {
    for_each = toset(var.budget_alerts_usd)
    content {
      comparison_operator       = "GREATER_THAN"
      notification_type         = "ACTUAL"
      threshold                 = notification.value
      threshold_type            = "ABSOLUTE_VALUE"
      subscriber_sns_topic_arns = [aws_sns_topic.alerts.arn]
    }
  }
}

resource "aws_cloudtrail" "this" {
  # checkov:skip=CKV_AWS_252: a notice per log file would flood the alert topic
  name                          = var.name
  s3_bucket_name                = aws_s3_bucket.trail.id
  is_multi_region_trail         = true
  include_global_service_events = true
  enable_log_file_validation    = true
  kms_key_id                    = var.kms_key_arn
  cloud_watch_logs_group_arn    = "${aws_cloudwatch_log_group.trail.arn}:*"
  cloud_watch_logs_role_arn     = aws_iam_role.trail.arn
  depends_on                    = [aws_s3_bucket_policy.trail]
}

resource "aws_cloudwatch_log_group" "trail" {
  name              = "/relay/${var.name}/cloudtrail"
  retention_in_days = var.log_retention_days
  kms_key_id        = var.kms_key_arn
}

resource "aws_iam_role" "trail" {
  name = "${var.name}-cloudtrail"
  assume_role_policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect    = "Allow"
      Principal = { Service = "cloudtrail.amazonaws.com" }
      Action    = "sts:AssumeRole"
    }]
  })
}

resource "aws_iam_role_policy" "trail" {
  name = "write-trail-logs"
  role = aws_iam_role.trail.id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect   = "Allow"
      Action   = ["logs:CreateLogStream", "logs:PutLogEvents"]
      Resource = "${aws_cloudwatch_log_group.trail.arn}:*"
    }]
  })
}

resource "aws_s3_bucket" "trail" {
  # checkov:skip=CKV_AWS_18: this is a log bucket; logging it would need a third bucket
  # checkov:skip=CKV_AWS_144: one region is enough for a demo's trail
  # checkov:skip=CKV2_AWS_62: nothing needs to react to new trail files
  bucket        = "${var.name}-cloudtrail-${var.account_id}"
  force_destroy = true # `terraform destroy` removes the trail with the demo
}

resource "aws_s3_bucket_server_side_encryption_configuration" "trail" {
  bucket = aws_s3_bucket.trail.id
  rule {
    apply_server_side_encryption_by_default {
      sse_algorithm     = "aws:kms"
      kms_master_key_id = var.kms_key_arn
    }
    bucket_key_enabled = true
  }
}

resource "aws_s3_bucket_versioning" "trail" {
  bucket = aws_s3_bucket.trail.id
  versioning_configuration {
    status = "Enabled"
  }
}

resource "aws_s3_bucket_public_access_block" "trail" {
  bucket                  = aws_s3_bucket.trail.id
  block_public_acls       = true
  block_public_policy     = true
  ignore_public_acls      = true
  restrict_public_buckets = true
}

resource "aws_s3_bucket_lifecycle_configuration" "trail" {
  bucket = aws_s3_bucket.trail.id
  rule {
    id     = "expire"
    status = "Enabled"
    filter {}
    expiration {
      days = var.log_retention_days
    }
    noncurrent_version_expiration {
      noncurrent_days = 7
    }
    abort_incomplete_multipart_upload {
      days_after_initiation = 7
    }
  }
}

resource "aws_s3_bucket_policy" "trail" {
  bucket = aws_s3_bucket.trail.id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Sid       = "CloudTrailChecksAcl"
        Effect    = "Allow"
        Principal = { Service = "cloudtrail.amazonaws.com" }
        Action    = "s3:GetBucketAcl"
        Resource  = aws_s3_bucket.trail.arn
        Condition = { StringEquals = { "aws:SourceArn" = local.trail_arn } }
      },
      {
        Sid       = "CloudTrailWrites"
        Effect    = "Allow"
        Principal = { Service = "cloudtrail.amazonaws.com" }
        Action    = "s3:PutObject"
        Resource  = "${aws_s3_bucket.trail.arn}/AWSLogs/${var.account_id}/*"
        Condition = {
          StringEquals = {
            "s3:x-amz-acl"  = "bucket-owner-full-control"
            "aws:SourceArn" = local.trail_arn
          }
        }
      },
      {
        Sid       = "TlsOnly"
        Effect    = "Deny"
        Principal = "*"
        Action    = "s3:*"
        Resource  = [aws_s3_bucket.trail.arn, "${aws_s3_bucket.trail.arn}/*"]
        Condition = { Bool = { "aws:SecureTransport" = "false" } }
      },
    ]
  })
}
