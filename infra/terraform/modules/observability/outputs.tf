output "alerts_topic_arn" {
  value = aws_sns_topic.alerts.arn
}

output "alarm_names" {
  value = [
    aws_cloudwatch_metric_alarm.security_event.alarm_name,
    aws_cloudwatch_metric_alarm.approval_queue.alarm_name,
    aws_cloudwatch_metric_alarm.tool_errors.alarm_name,
    aws_cloudwatch_metric_alarm.daily_cost.alarm_name,
  ]
}
