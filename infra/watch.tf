# Alarms by email. There is none on 5xx answers: the closed shop answers 503 by design.

resource "aws_sns_topic" "alerts" {
  name = "${local.name}-alerts"
}

resource "aws_sns_topic_subscription" "email" {
  # Only the answer "is it empty" is shown, never the address.
  count = nonsensitive(var.alert_email != "") ? 1 : 0

  topic_arn = aws_sns_topic.alerts.arn
  protocol  = "email"
  endpoint  = var.alert_email
}

resource "aws_cloudwatch_log_metric_filter" "error" {
  for_each = local.functions

  name           = "${local.name}-${each.key}-error"
  log_group_name = aws_cloudwatch_log_group.fn[each.key].name
  pattern        = "{ $.level = \"ERROR\" }"

  # All three count into one metric, so one alarm is enough.
  metric_transformation {
    namespace = local.name
    name      = "ErrorLines"
    value     = "1"
  }
}

resource "aws_cloudwatch_log_metric_filter" "tick" {
  name           = "${local.name}-tick-ok"
  log_group_name = aws_cloudwatch_log_group.fn["worker"].name
  pattern        = "{ $.event = \"tick_ok\" }"

  metric_transformation {
    namespace = local.name
    name      = "TickOk"
    value     = "1"
  }
}

resource "aws_cloudwatch_metric_alarm" "error" {
  alarm_name          = "${local.name}-error-lines"
  alarm_description   = "The app wrote an ERROR line. Look in the log groups /aws/lambda/${local.name}-*."
  namespace           = local.name
  metric_name         = "ErrorLines"
  statistic           = "Sum"
  period              = 300
  evaluation_periods  = 1
  threshold           = 1
  comparison_operator = "GreaterThanOrEqualToThreshold"
  treat_missing_data  = "notBreaching"
  alarm_actions       = [aws_sns_topic.alerts.arn]

  depends_on = [aws_cloudwatch_log_metric_filter.error]
}

resource "aws_cloudwatch_metric_alarm" "lambda" {
  for_each = { for p in setproduct(local.functions, ["Errors", "Throttles"]) : "${p[0]}-${lower(p[1])}" => p }

  alarm_name          = "${local.name}-${each.key}"
  alarm_description   = each.value[1] == "Errors" ? "The function ${each.value[0]} crashed or ran out of time." : "AWS refused to start the function ${each.value[0]}: too many at the same time."
  namespace           = "AWS/Lambda"
  metric_name         = each.value[1]
  dimensions          = { FunctionName = "${local.name}-${each.value[0]}" }
  statistic           = "Sum"
  period              = 300
  evaluation_periods  = 1
  threshold           = 1
  comparison_operator = "GreaterThanOrEqualToThreshold"
  treat_missing_data  = "notBreaching"
  alarm_actions       = [aws_sns_topic.alerts.arn]
}

# The worker settles payments and sends mail. If it stops, nobody would notice without this.
resource "aws_cloudwatch_metric_alarm" "tick" {
  alarm_name          = "${local.name}-worker-silent"
  alarm_description   = "The worker has not finished a round for 10 minutes: payments and mail stand still."
  namespace           = local.name
  metric_name         = "TickOk"
  statistic           = "Sum"
  period              = 60
  evaluation_periods  = 10
  datapoints_to_alarm = 10
  threshold           = 1
  comparison_operator = "LessThanThreshold"
  treat_missing_data  = "breaching"
  alarm_actions       = [aws_sns_topic.alerts.arn]
  ok_actions          = [aws_sns_topic.alerts.arn]

  depends_on = [aws_cloudwatch_log_metric_filter.tick, aws_cloudwatch_event_target.tick]
}
