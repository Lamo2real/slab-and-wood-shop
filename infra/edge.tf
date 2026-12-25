# CloudFront: one distribution per site. Pictures, fonts and style come from S3, everything else from the API.
locals {
  # path => S3 origin. What S3 doesn't have is asked from the API, so a missing picture gives the site's own answer.
  file_paths = {
    shop  = { "/img/*" = "static", "/font/*" = "static", "/uploads/*" = "uploads", "/style.css" = "static", "/motion.js" = "static", "/sound.js" = "static" }
    admin = { "/img/*" = "static", "/font/*" = "static", "/uploads/*" = "uploads", "/sound.js" = "static" }
  }
  buckets = { static = aws_s3_bucket.static, uploads = aws_s3_bucket.uploads }

  # AWS's own policies, the same id in every account.
  caching_disabled       = "4135ea2d-6df8-44a3-9df3-4b5a84be39ad"
  all_viewer_except_host = "b689b0a8-53d0-40ab-baf2-68738e2966ac"

  header_sets = merge([for site in ["shop", "admin"] : {
    (site)         = { hidden = site == "admin" || !var.search_visible, font = false }
    "${site}-font" = { hidden = site == "admin" || !var.search_visible, font = true }
  }]...)
}

resource "aws_cloudfront_key_value_store" "edge" {
  name    = "${local.name}-edge"
  comment = "Holds the origin key, put there by tools/origin_key.py, never by Terraform"
}

resource "aws_cloudfront_function" "viewer" {
  name                         = "${local.name}-viewer"
  runtime                      = "cloudfront-js-2.0"
  code                         = file("${path.module}/edge.js")
  publish                      = true
  key_value_store_associations = [aws_cloudfront_key_value_store.edge.arn]
}

resource "aws_cloudfront_origin_access_control" "s3" {
  name                              = "${local.name}-s3"
  origin_access_control_origin_type = "s3"
  signing_behavior                  = "always"
  signing_protocol                  = "sigv4"
}

# The files' own Cache-Control decides. No cookie, header or query in the key: they never change a file.
resource "aws_cloudfront_cache_policy" "files" {
  name        = "${local.name}-files"
  min_ttl     = 0
  default_ttl = 0
  max_ttl     = 31536000

  parameters_in_cache_key_and_forwarded_to_origin {
    enable_accept_encoding_brotli = true
    enable_accept_encoding_gzip   = true
    cookies_config { cookie_behavior = "none" }
    headers_config { header_behavior = "none" }
    query_strings_config { query_string_behavior = "none" }
  }
}

# Only what the API needs when S3 has no such file. Never cookies here: answers can be shared between visitors.
resource "aws_cloudfront_origin_request_policy" "files" {
  name = "${local.name}-files"
  cookies_config { cookie_behavior = "none" }
  query_strings_config { query_string_behavior = "none" }
  headers_config {
    header_behavior = "whitelist"
    headers { items = ["x-origin-verify", "x-viewer-host", "x-viewer-uri"] }
  }
}

# The same security headers as web.py sends. Set here too, because S3 can't send them.
resource "aws_cloudfront_response_headers_policy" "web" {
  for_each = local.header_sets
  name     = "${local.name}-${each.key}"

  security_headers_config {
    content_type_options { override = true }
    frame_options {
      frame_option = "DENY"
      override     = true
    }
    referrer_policy {
      referrer_policy = "same-origin"
      override        = true
    }
    content_security_policy {
      content_security_policy = "default-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' blob: data:; object-src 'none'; base-uri 'none'; form-action 'self' https://checkout.stripe.com; frame-ancestors 'none'"
      override                = true
    }
    strict_transport_security {
      access_control_max_age_sec = 31536000
      override                   = true
    }
  }

  dynamic "custom_headers_config" {
    for_each = each.value.hidden ? [1] : []
    content {
      items {
        header   = "X-Robots-Tag"
        value    = "noindex, nofollow"
        override = true
      }
    }
  }

  dynamic "cors_config" {
    for_each = each.value.font ? [1] : []
    content {
      access_control_allow_credentials = false
      origin_override                  = true
      access_control_allow_headers { items = ["*"] }
      access_control_allow_methods { items = ["GET", "HEAD"] }
      access_control_allow_origins { items = ["*"] }
    }
  }
}

resource "aws_cloudfront_distribution" "web" {
  for_each        = aws_apigatewayv2_api.web
  comment         = "${local.name}-${each.key}"
  enabled         = true
  is_ipv6_enabled = true
  http_version    = "http2and3"
  price_class     = "PriceClass_100"
  # var.domain directly, never local.hosts: that one is built from this distribution.
  aliases = !local.live ? [] : each.key == "shop" ? [var.domain, "www.${var.domain}"] : ["admin.${var.domain}"]

  origin {
    origin_id   = "api"
    domain_name = replace(each.value.api_endpoint, "https://", "")
    custom_origin_config {
      http_port              = 80
      https_port             = 443
      origin_protocol_policy = "https-only"
      origin_ssl_protocols   = ["TLSv1.2"]
      origin_read_timeout    = 30
    }
  }

  dynamic "origin" {
    for_each = local.buckets
    content {
      origin_id                = origin.key
      domain_name              = origin.value.bucket_regional_domain_name
      origin_access_control_id = aws_cloudfront_origin_access_control.s3.id
    }
  }

  # S3 answers 403 for a file that doesn't exist, because CloudFront may not list the bucket.
  dynamic "origin_group" {
    for_each = local.buckets
    content {
      origin_id = "${origin_group.key}-or-api"
      failover_criteria { status_codes = [403, 404] }
      member { origin_id = origin_group.key }
      member { origin_id = "api" }
    }
  }

  default_cache_behavior {
    target_origin_id           = "api"
    viewer_protocol_policy     = "redirect-to-https"
    allowed_methods            = ["GET", "HEAD", "OPTIONS", "PUT", "POST", "PATCH", "DELETE"]
    cached_methods             = ["GET", "HEAD"]
    compress                   = true
    cache_policy_id            = local.caching_disabled
    origin_request_policy_id   = local.all_viewer_except_host
    response_headers_policy_id = aws_cloudfront_response_headers_policy.web[each.key].id
    function_association {
      event_type   = "viewer-request"
      function_arn = aws_cloudfront_function.viewer.arn
    }
  }

  dynamic "ordered_cache_behavior" {
    for_each = local.file_paths[each.key]
    content {
      path_pattern               = ordered_cache_behavior.key
      target_origin_id           = "${ordered_cache_behavior.value}-or-api"
      viewer_protocol_policy     = "redirect-to-https"
      allowed_methods            = ["GET", "HEAD"] # only these can fall back to the API
      cached_methods             = ["GET", "HEAD"]
      compress                   = true
      cache_policy_id            = aws_cloudfront_cache_policy.files.id
      origin_request_policy_id   = aws_cloudfront_origin_request_policy.files.id
      response_headers_policy_id = aws_cloudfront_response_headers_policy.web[ordered_cache_behavior.key == "/font/*" ? "${each.key}-font" : each.key].id
      function_association {
        event_type   = "viewer-request"
        function_arn = aws_cloudfront_function.viewer.arn
      }
    }
  }

  # CloudFront otherwise remembers errors for 10 seconds, whatever the answer says about caching.
  dynamic "custom_error_response" {
    for_each = toset([403, 404, 500, 502, 503, 504])
    content {
      error_code            = custom_error_response.value
      error_caching_min_ttl = 0
    }
  }

  restrictions {
    geo_restriction { restriction_type = "none" }
  }

  viewer_certificate {
    cloudfront_default_certificate = !local.live
    acm_certificate_arn            = local.live ? aws_acm_certificate_validation.web[0].certificate_arn : null
    ssl_support_method             = local.live ? "sni-only" : null
    minimum_protocol_version       = local.live ? "TLSv1.2_2021" : null
  }

  lifecycle { prevent_destroy = true }
}

# Only our own two distributions may read, and only over HTTPS.
resource "aws_s3_bucket_policy" "files" {
  for_each = local.buckets
  bucket   = each.value.id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Sid       = "CloudFrontReads"
        Effect    = "Allow"
        Principal = { Service = "cloudfront.amazonaws.com" }
        Action    = "s3:GetObject"
        Resource  = "${each.value.arn}/${each.key == "uploads" ? "uploads/*" : "*"}"
        Condition = { StringEquals = { "aws:SourceArn" = [for d in aws_cloudfront_distribution.web : d.arn] } }
      },
      {
        Sid       = "OnlyHttps"
        Effect    = "Deny"
        Principal = "*"
        Action    = "s3:*"
        Resource  = [each.value.arn, "${each.value.arn}/*"]
        Condition = { Bool = { "aws:SecureTransport" = "false" } }
      },
    ]
  })
}
