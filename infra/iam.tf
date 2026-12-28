# One role per function. No role may scan or delete the table, and none has rights to a KMS key:
# the secrets use the free key of Parameter Store, which AWS lets its users use through SSM.

locals {
  ssm_arn = "arn:aws:ssm:${local.region}:${local.account}:parameter${local.ssm_prefix}"

  item_read  = ["dynamodb:GetItem", "dynamodb:Query"]
  item_write = ["dynamodb:PutItem", "dynamodb:UpdateItem", "dynamodb:DeleteItem"]
  item_all   = concat(local.item_read, local.item_write, ["dynamodb:ConditionCheckItem", "dynamodb:BatchWriteItem"])

  # Partitions of the table that the public shop may use. Accounts, sessions, login links
  # and campaigns are missing on purpose. SALE and PRICELOG may be read, never written.
  # RATE: only the shop's own limits (sign-up, wait, question, test purchase), never those of the admin login.
  shop_both = [
    "PRODUCT", "DISCOUNT", "PCODE", "CODE#*", "SUB", "SUBMAIL#*", "ORDER", "REF#*", "CS#*",
    "PENDING", "BUYER#*", "WAIT", "RATE#s*", "RATE#w*", "RATE#q*", "RATE#t*",
    "RATE#r*", "CASE", "REFUND", "REFUNDING",
  ]
  shop_read  = concat(local.shop_both, ["PRICE", "STORE", "POST", "SETTING", "SALE", "PRICELOG"])
  shop_write = concat(local.shop_both, ["JOB", "SEQ"])
  shop_check = concat(local.shop_both, ["SETTING"])

  shop_items = {
    ShopRead  = { actions = local.item_read, keys = local.shop_read }
    ShopWrite = { actions = local.item_write, keys = local.shop_write }
    ShopCheck = { actions = ["dynamodb:ConditionCheckItem"], keys = local.shop_check }
  }

  # Names below local.ssm_prefix, per function.
  ssm_rights = {
    shop = {
      SecretRead = { actions = ["ssm:GetParameter"], names = ["origin-key", "master", "sealed/*"] }
    }
    admin = {
      SecretRead = { actions = ["ssm:GetParameter"], names = ["origin-key", "master", "smtp", "sealed/*"] }
      SecretKeep = {
        actions = ["ssm:PutParameter", "ssm:AddTagsToResource", "ssm:DeleteParameter"]
        names   = ["sealed/*"]
      }
      SetupLinkDelete = { actions = ["ssm:DeleteParameter"], names = ["setup-link"] }
    }
    worker = {
      SecretRead = { actions = ["ssm:GetParameter"], names = ["master", "smtp", "sealed/*"] }
      SecretPut  = { actions = ["ssm:PutParameter"], names = ["master", "setup-link"] }
    }
  }
}

data "aws_iam_policy_document" "assume" {
  statement {
    actions = ["sts:AssumeRole"]

    principals {
      type        = "Service"
      identifiers = ["lambda.amazonaws.com"]
    }
  }
}

resource "aws_iam_role" "fn" {
  for_each = local.functions

  name               = "${local.name}-${each.key}"
  assume_role_policy = data.aws_iam_policy_document.assume.json

  # Made by infra/bootstrap. The deploy role can only make roles that carry it.
  permissions_boundary = "arn:aws:iam::${local.account}:policy/slabwood-boundary"
}

data "aws_iam_policy_document" "fn" {
  for_each = local.functions

  statement {
    sid       = "OwnLogs"
    actions   = ["logs:CreateLogStream", "logs:PutLogEvents"]
    resources = ["${aws_cloudwatch_log_group.fn[each.key].arn}:*"]
  }

  dynamic "statement" {
    for_each = local.ssm_rights[each.key]

    content {
      sid       = statement.key
      actions   = statement.value.actions
      resources = [for n in statement.value.names : "${local.ssm_arn}/${n}"]
    }
  }

  # The shop: an allow list of partitions.
  dynamic "statement" {
    for_each = each.key == "shop" ? local.shop_items : {}

    content {
      sid       = statement.key
      actions   = statement.value.actions
      resources = [aws_dynamodb_table.main.arn]

      condition {
        test     = "ForAllValues:StringLike"
        variable = "dynamodb:LeadingKeys"
        values   = statement.value.keys
      }

      # ForAllValues is also true when there is no key at all, so a key is demanded.
      condition {
        test     = "Null"
        variable = "dynamodb:LeadingKeys"
        values   = ["false"]
      }
    }
  }

  dynamic "statement" {
    for_each = each.key == "shop" ? [] : [1]

    content {
      sid       = "Items"
      actions   = local.item_all
      resources = [aws_dynamodb_table.main.arn]
    }
  }

  dynamic "statement" {
    for_each = each.key == "worker" ? [] : [1]

    content {
      sid       = "Kick"
      actions   = ["lambda:InvokeFunction"]
      resources = [local.worker_arn]
    }
  }

  dynamic "statement" {
    for_each = each.key == "admin" ? [1] : []

    content {
      sid       = "PictureUpload"
      actions   = ["s3:PutObject"]
      resources = ["${aws_s3_bucket.uploads.arn}/uploads/*"]
    }
  }
}

resource "aws_iam_role_policy" "fn" {
  for_each = local.functions

  name   = "rights"
  role   = aws_iam_role.fn[each.key].id
  policy = data.aws_iam_policy_document.fn[each.key].json
}
