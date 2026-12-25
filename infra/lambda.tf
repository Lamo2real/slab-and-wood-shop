# Three functions from one zip. The public shop has its own role with few rights.

locals {
  functions = toset(["shop", "admin", "worker"])

  # Written out, not read from the function: the function waits for its rights,
  # so the rights cannot wait for the function.
  worker_name = "${local.name}-worker"
  worker_arn  = "arn:aws:lambda:${local.region}:${local.account}:function:${local.worker_name}"

  # The zip does not exist when the code is only validated.
  package_hash = fileexists(var.package_path) ? filebase64sha256(var.package_path) : null

  # No secrets here: only names of where they are kept.
  environment = {
    SHOP_HOST      = local.hosts.shop
    ADMIN_HOST     = local.hosts.admin
    SHOP_ALIASES   = local.aliases.shop
    ADMIN_ALIASES  = local.aliases.admin
    HTTPS          = "1"
    APPROVED       = var.launch_approved ? "1" : "0"
    TABLE          = aws_dynamodb_table.main.name
    UPLOADS_BUCKET = aws_s3_bucket.uploads.id
    WORKER         = local.worker_name
    SSM_PREFIX     = local.ssm_prefix
  }
}

# Made here and not by Lambda itself, so that logs are deleted after 30 days.
resource "aws_cloudwatch_log_group" "fn" {
  for_each = local.functions

  name              = "/aws/lambda/${local.name}-${each.key}"
  retention_in_days = 30
}

resource "aws_lambda_function" "web" {
  for_each = toset(["shop", "admin"])

  function_name    = "${local.name}-${each.key}"
  role             = aws_iam_role.fn[each.key].arn
  handler          = "slab.entry.web"
  runtime          = "python3.14"
  architectures    = ["arm64"]
  memory_size      = 1024
  timeout          = 29 # API Gateway gives up after 30 seconds
  filename         = var.package_path
  source_code_hash = local.package_hash

  environment {
    variables = merge(local.environment, { SITE = each.key })
  }

  # The app writes its own JSON lines, one per event.
  logging_config {
    log_format = "Text"
    log_group  = aws_cloudwatch_log_group.fn[each.key].name
  }

  depends_on = [aws_iam_role_policy.fn]
}

resource "aws_lambda_function" "worker" {
  function_name    = local.worker_name
  role             = aws_iam_role.fn["worker"].arn
  handler          = "slab.entry.worker"
  runtime          = "python3.14"
  architectures    = ["arm64"]
  memory_size      = 512
  timeout          = 90
  filename         = var.package_path
  source_code_hash = local.package_hash

  environment {
    variables = local.environment
  }

  logging_config {
    log_format = "Text"
    log_group  = aws_cloudwatch_log_group.fn["worker"].name
  }

  depends_on = [aws_iam_role_policy.fn]
}

# A failed run is not repeated: the jobs are in the database and the next minute takes them.
resource "aws_lambda_function_event_invoke_config" "worker" {
  function_name                = aws_lambda_function.worker.function_name
  maximum_retry_attempts       = 0
  maximum_event_age_in_seconds = 60
}

resource "aws_cloudwatch_event_rule" "tick" {
  name                = "${local.name}-tick"
  description         = "Starts the worker every minute"
  schedule_expression = "rate(1 minute)"
}

resource "aws_lambda_permission" "tick" {
  statement_id  = "tick"
  action        = "lambda:InvokeFunction"
  function_name = aws_lambda_function.worker.function_name
  principal     = "events.amazonaws.com"
  source_arn    = aws_cloudwatch_event_rule.tick.arn
}

resource "aws_cloudwatch_event_target" "tick" {
  rule  = aws_cloudwatch_event_rule.tick.name
  arn   = aws_lambda_function.worker.arn
  input = jsonencode({ job = "tick" })

  retry_policy {
    maximum_retry_attempts       = 0
    maximum_event_age_in_seconds = 60
  }

  depends_on = [aws_lambda_permission.tick, aws_lambda_function_event_invoke_config.worker]
}
