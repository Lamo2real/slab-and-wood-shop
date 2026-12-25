# One HTTP API per site. Only CloudFront knows the secret header, so a direct call gets a bare 403 from the function.
locals {
  # Checking a password is slow on purpose, so these addresses get a tighter limit. Only the admin site has them.
  slow_routes = ["POST /api/login", "POST /api/setup", "POST /api/reset", "POST /api/forgot"]
}

resource "aws_apigatewayv2_api" "web" {
  for_each      = toset(["shop", "admin"])
  name          = "${local.name}-${each.key}"
  protocol_type = "HTTP"
}

resource "aws_apigatewayv2_integration" "web" {
  for_each               = aws_apigatewayv2_api.web
  api_id                 = each.value.id
  integration_type       = "AWS_PROXY"
  integration_uri        = aws_lambda_function.web[each.key].invoke_arn
  payload_format_version = "2.0"
  timeout_milliseconds   = 30000 # the function itself stops at 29 s
}

resource "aws_apigatewayv2_route" "default" {
  for_each  = aws_apigatewayv2_api.web
  api_id    = each.value.id
  route_key = "$default"
  target    = "integrations/${aws_apigatewayv2_integration.web[each.key].id}"
}

resource "aws_apigatewayv2_route" "slow" {
  for_each  = toset(local.slow_routes)
  api_id    = aws_apigatewayv2_api.web["admin"].id
  route_key = each.key
  target    = "integrations/${aws_apigatewayv2_integration.web["admin"].id}"
}

resource "aws_cloudwatch_log_group" "api" {
  for_each          = aws_apigatewayv2_api.web
  name              = "/aws/vendedlogs/${local.name}-api-${each.key}"
  retention_in_days = 30
}

resource "aws_apigatewayv2_stage" "web" {
  for_each    = aws_apigatewayv2_api.web
  api_id      = each.value.id
  name        = "$default"
  auto_deploy = true

  default_route_settings {
    throttling_rate_limit  = 10
    throttling_burst_limit = 20
  }

  dynamic "route_settings" {
    for_each = each.key == "admin" ? local.slow_routes : []
    content {
      route_key              = route_settings.value
      throttling_rate_limit  = 5
      throttling_burst_limit = 10
    }
  }

  # Never the query (it can hold signed tickets), an address or a header.
  access_log_settings {
    destination_arn = aws_cloudwatch_log_group.api[each.key].arn
    format = jsonencode({
      id      = "$context.requestId"
      method  = "$context.httpMethod"
      path    = "$context.path"
      status  = "$context.status"
      latency = "$context.responseLatency"
      error   = "$context.integrationErrorMessage"
    })
  }

  depends_on = [aws_apigatewayv2_route.slow] # a limit can only be set on a route that exists
}

resource "aws_lambda_permission" "api" {
  for_each      = aws_apigatewayv2_api.web
  statement_id  = "api"
  action        = "lambda:InvokeFunction"
  function_name = aws_lambda_function.web[each.key].function_name
  principal     = "apigateway.amazonaws.com"
  source_arn    = "${each.value.execution_arn}/*"
}
