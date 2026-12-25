# What must never be lost: the database and the uploaded pictures.

resource "aws_dynamodb_table" "main" {
  name                        = local.name
  billing_mode                = "PAY_PER_REQUEST"
  hash_key                    = "pk"
  range_key                   = "sk"
  deletion_protection_enabled = true

  attribute {
    name = "pk"
    type = "S"
  }

  attribute {
    name = "sk"
    type = "S"
  }

  ttl {
    attribute_name = "ttl"
    enabled        = true
  }

  point_in_time_recovery {
    enabled                 = true
    recovery_period_in_days = 35
  }

  lifecycle {
    prevent_destroy = true
  }
}

# Bucket names are shared by all of AWS, so the account number makes ours unique.
resource "aws_s3_bucket" "static" {
  bucket = "${local.name}-static-${local.account}"
}

resource "aws_s3_bucket" "uploads" {
  bucket = "${local.name}-uploads-${local.account}"

  lifecycle {
    prevent_destroy = true
  }
}

# Only CloudFront may read the buckets (bucket policies in edge.tf).
resource "aws_s3_bucket_public_access_block" "private" {
  for_each = { static = aws_s3_bucket.static.id, uploads = aws_s3_bucket.uploads.id }

  bucket                  = each.value
  block_public_acls       = true
  block_public_policy     = true
  ignore_public_acls      = true
  restrict_public_buckets = true
}

# A picture that is overwritten or deleted by mistake can be brought back for 90 days.
resource "aws_s3_bucket_versioning" "uploads" {
  bucket = aws_s3_bucket.uploads.id

  versioning_configuration {
    status = "Enabled"
  }
}

resource "aws_s3_bucket_lifecycle_configuration" "uploads" {
  bucket     = aws_s3_bucket.uploads.id
  depends_on = [aws_s3_bucket_versioning.uploads]

  rule {
    id     = "old-versions"
    status = "Enabled"
    filter {}

    noncurrent_version_expiration {
      noncurrent_days = 90
    }

    abort_incomplete_multipart_upload {
      days_after_initiation = 7
    }
  }
}
