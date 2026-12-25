# The shop's own pictures, fonts, style and script. The key is the address without its first slash.
locals {
  public_dir = "${path.module}/../app/public"
  mime = {
    css   = "text/css; charset=utf-8"
    js    = "text/javascript; charset=utf-8"
    jpg   = "image/jpeg"
    png   = "image/png"
    webp  = "image/webp"
    woff2 = "font/woff2"
    ttf   = "font/ttf"
  }
}

resource "aws_s3_object" "static" {
  for_each      = toset([for f in fileset(local.public_dir, "**") : f if !startswith(basename(f), ".")]) # not .DS_Store
  bucket        = aws_s3_bucket.static.id
  key           = each.key
  source        = "${local.public_dir}/${each.key}"
  source_hash   = filemd5("${local.public_dir}/${each.key}")
  content_type  = lookup(local.mime, lower(reverse(split(".", each.key))[0]), "application/octet-stream")
  cache_control = can(regex("^(img|font)/", each.key)) ? "public, max-age=3600" : "no-cache"
}
