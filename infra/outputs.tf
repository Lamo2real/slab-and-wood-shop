output "shop_url" {
  value = "https://${local.hosts.shop}"
}

output "admin_url" {
  value = "https://${local.hosts.admin}"
}

# Sensitive, so that the pipeline's public log never shows how to go around CloudFront.
output "api_urls" {
  value     = { for k, a in aws_apigatewayv2_api.web : k => a.api_endpoint }
  sensitive = true
}

output "worker_name" {
  value = aws_lambda_function.worker.function_name
}

output "kvs_arn" {
  value = aws_cloudfront_key_value_store.edge.arn
}

output "table_name" {
  value = aws_dynamodb_table.main.name
}

output "certificate_records" {
  description = "DNS records to add by hand when the domain is not in Route 53."
  value       = values(local.certificate_records)
}
