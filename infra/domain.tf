# The shop's own address. Everything here is empty until var.domain is set.
# Step 1: set domain, and add certificate_records where the DNS is. Step 2: when the certificate is issued, set domain_live.
locals {
  live = var.domain != "" && var.domain_live

  hosts = {
    shop  = local.live ? var.domain : aws_cloudfront_distribution.web["shop"].domain_name
    admin = local.live ? "admin.${var.domain}" : aws_cloudfront_distribution.web["admin"].domain_name
  }
  # Old addresses that must keep working after the move.
  aliases = {
    shop  = local.live ? "${aws_cloudfront_distribution.web["shop"].domain_name},www.${var.domain}" : ""
    admin = local.live ? aws_cloudfront_distribution.web["admin"].domain_name : ""
  }

  domain_sites = var.domain == "" ? {} : { (var.domain) = "shop", "www.${var.domain}" = "shop", "admin.${var.domain}" = "admin" }
  route53      = var.zone_id != ""

  # host => the record that proves we own it
  certificate_records = { for o in try(aws_acm_certificate.site[0].domain_validation_options, []) : o.domain_name => {
    name  = o.resource_record_name
    type  = o.resource_record_type
    value = o.resource_record_value
  } }
}

resource "aws_acm_certificate" "site" {
  count                     = var.domain == "" ? 0 : 1
  region                    = "us-east-1" # CloudFront only takes certificates from here
  domain_name               = var.domain
  subject_alternative_names = ["www.${var.domain}", "admin.${var.domain}"]
  validation_method         = "DNS"
  lifecycle { create_before_destroy = true } # the old one is in use until the distributions have changed
}

resource "aws_route53_record" "certificate" {
  for_each        = local.route53 ? local.domain_sites : {}
  zone_id         = var.zone_id
  name            = local.certificate_records[each.key].name
  type            = local.certificate_records[each.key].type
  records         = [local.certificate_records[each.key].value]
  ttl             = 300
  allow_overwrite = true
}

# Only waits. Stops early, so a forgotten DNS record doesn't block the pipeline for an hour.
resource "aws_acm_certificate_validation" "web" {
  count           = local.live ? 1 : 0
  region          = "us-east-1"
  certificate_arn = aws_acm_certificate.site[0].arn
  depends_on      = [aws_route53_record.certificate]
  timeouts { create = "15m" }
}

locals {
  site_records = local.live && local.route53 ? merge([for host, site in local.domain_sites : {
    "${host} A"    = { host = host, site = site, type = "A" }
    "${host} AAAA" = { host = host, site = site, type = "AAAA" }
  }]...) : {}
}

resource "aws_route53_record" "site" {
  for_each = local.site_records
  zone_id  = var.zone_id
  name     = each.value.host
  type     = each.value.type
  alias {
    name                   = aws_cloudfront_distribution.web[each.value.site].domain_name
    zone_id                = aws_cloudfront_distribution.web[each.value.site].hosted_zone_id
    evaluate_target_health = false
  }
}
