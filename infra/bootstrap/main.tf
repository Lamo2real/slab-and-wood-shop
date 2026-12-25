# Run once by a person with admin access. After this, GitHub deploys everything through the pipeline.
# Creates: the bucket for Terraform's state, the role GitHub signs in with (no stored keys), and the limit for the shop's own roles.
terraform {
  required_version = "~> 1.15"
  required_providers {
    aws = { source = "hashicorp/aws", version = "~> 6.0" }
  }
  backend "s3" {} # bucket given at init, see README.md
}

provider "aws" {
  region              = local.region
  allowed_account_ids = [local.account]
  default_tags { tags = { app = "slabwood", managedBy = "bootstrap" } }
}

locals {
  account = "552687213402"
  region  = "eu-north-1"
  # GitHub's fixed numbers for the owner and the repository, so a renamed or re-created repository can't use the role.
  subject  = "repo:Lamo2real@143636021/slab-and-wood-shop@1510849832:environment:production"
  state    = "arn:aws:s3:::${aws_s3_bucket.state.bucket}"
  regional = "${local.region}:${local.account}"
  iam      = "arn:aws:iam::${local.account}"
}

data "aws_iam_openid_connect_provider" "github" {
  url = "https://token.actions.githubusercontent.com" # shared by all projects in the account
}

# ---------- Terraform's state ----------
resource "aws_s3_bucket" "state" {
  bucket = "slabwood-tfstate-${local.account}"
  lifecycle { prevent_destroy = true }
}

resource "aws_s3_bucket_versioning" "state" {
  bucket = aws_s3_bucket.state.id
  versioning_configuration { status = "Enabled" }
}

resource "aws_s3_bucket_server_side_encryption_configuration" "state" {
  bucket = aws_s3_bucket.state.id
  rule {
    apply_server_side_encryption_by_default { sse_algorithm = "AES256" }
  }
}

resource "aws_s3_bucket_public_access_block" "state" {
  bucket                  = aws_s3_bucket.state.id
  block_public_acls       = true
  block_public_policy     = true
  ignore_public_acls      = true
  restrict_public_buckets = true
}

resource "aws_s3_bucket_policy" "state" {
  bucket     = aws_s3_bucket.state.id
  depends_on = [aws_s3_bucket_public_access_block.state]
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Sid       = "OnlyHttps", Effect = "Deny", Principal = "*", Action = "s3:*", Resource = [local.state, "${local.state}/*"]
      Condition = { Bool = { "aws:SecureTransport" = "false" } }
    }]
  })
}

# ---------- the most the shop's own functions can ever be allowed ----------
resource "aws_iam_policy" "boundary" {
  name = "slabwood-boundary"
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      { Sid = "Data", Effect = "Allow", Resource = "arn:aws:dynamodb:${local.regional}:table/slabwood-prod*"
      Action = ["dynamodb:GetItem", "dynamodb:BatchGetItem", "dynamodb:Query", "dynamodb:PutItem", "dynamodb:UpdateItem", "dynamodb:DeleteItem", "dynamodb:BatchWriteItem", "dynamodb:ConditionCheckItem"] },
      { Sid = "Secrets", Effect = "Allow", Resource = "arn:aws:ssm:${local.regional}:parameter/slabwood/prod/*"
      Action = ["ssm:GetParameter", "ssm:GetParameters", "ssm:PutParameter", "ssm:DeleteParameter", "ssm:AddTagsToResource"] },
      # only through Parameter Store, with the account's free key; a limit without this could block reading secrets
      { Sid = "SecretsKey", Effect = "Allow", Resource = "arn:aws:kms:${local.regional}:key/*", Action = ["kms:Decrypt", "kms:Encrypt", "kms:GenerateDataKey"]
      Condition = { StringEquals = { "kms:ViaService" = "ssm.${local.region}.amazonaws.com" } } },
      { Sid = "Pictures", Effect = "Allow", Resource = "arn:aws:s3:::slabwood-prod-*/*", Action = ["s3:GetObject", "s3:PutObject"] },
      { Sid = "Worker", Effect = "Allow", Resource = "arn:aws:lambda:${local.regional}:function:slabwood-prod-*", Action = "lambda:InvokeFunction" },
      { Sid = "Logs", Effect = "Allow", Resource = "arn:aws:logs:${local.regional}:log-group:/aws/lambda/slabwood-prod-*", Action = ["logs:CreateLogStream", "logs:PutLogEvents"] },
    ]
  })
}

# ---------- the role GitHub's pipeline signs in with ----------
resource "aws_iam_role" "deploy" {
  name                 = "slabwood-deploy"
  max_session_duration = 3600
  assume_role_policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect = "Allow", Action = "sts:AssumeRoleWithWebIdentity", Principal = { Federated = data.aws_iam_openid_connect_provider.github.arn }
      Condition = { StringEquals = {
        "token.actions.githubusercontent.com:aud" = "sts.amazonaws.com"
        "token.actions.githubusercontent.com:sub" = local.subject
      } }
    }]
  })
}

resource "aws_iam_role_policy_attachment" "deploy" {
  for_each   = { data = aws_iam_policy.data.arn, edge = aws_iam_policy.edge.arn, guard = aws_iam_policy.guard.arn }
  role       = aws_iam_role.deploy.name
  policy_arn = each.value
}

resource "aws_iam_policy" "data" {
  name = "slabwood-deploy-data"
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      { Sid = "StateBucket", Effect = "Allow", Resource = local.state, Action = ["s3:ListBucket", "s3:GetBucketLocation"] },
      { Sid = "StateFile", Effect = "Allow", Resource = ["${local.state}/site/prod.tfstate", "${local.state}/site/prod.tfstate.tflock"], Action = ["s3:GetObject", "s3:PutObject", "s3:DeleteObject"] },
      { Sid = "Buckets", Effect = "Allow", Resource = ["arn:aws:s3:::slabwood-prod-*", "arn:aws:s3:::slabwood-prod-*/*"], Action = "s3:*" },
      { Sid = "Tables", Effect = "Allow", Resource = ["arn:aws:dynamodb:${local.regional}:table/slabwood-prod", "arn:aws:dynamodb:${local.regional}:table/slabwood-prod/*"]
      Action = ["dynamodb:CreateTable", "dynamodb:UpdateTable", "dynamodb:Describe*", "dynamodb:List*", "dynamodb:TagResource", "dynamodb:UntagResource", "dynamodb:UpdateTimeToLive", "dynamodb:UpdateContinuousBackups"] },
      { Sid = "RaceTestTables", Effect = "Allow", Resource = "arn:aws:dynamodb:${local.regional}:table/slabwood-race-*", Action = "dynamodb:*" },
      { Sid = "Functions", Effect = "Allow", Resource = "arn:aws:lambda:${local.regional}:function:slabwood-prod-*", Action = "lambda:*" },
      { Sid = "Schedule", Effect = "Allow", Resource = "arn:aws:events:${local.regional}:rule/slabwood-prod-*", Action = "events:*" },
      { Sid = "Topics", Effect = "Allow", Resource = "arn:aws:sns:${local.regional}:slabwood-prod-*", Action = "sns:*" },
      { Sid = "Alarms", Effect = "Allow", Resource = "arn:aws:cloudwatch:${local.regional}:alarm:slabwood-prod-*", Action = "cloudwatch:*" },
      { Sid = "Logs", Effect = "Allow", Action = ["logs:CreateLogGroup", "logs:DeleteLogGroup", "logs:PutRetentionPolicy", "logs:TagResource", "logs:UntagResource", "logs:ListTagsForResource", "logs:*MetricFilter*"]
      Resource = ["arn:aws:logs:${local.regional}:log-group:/aws/lambda/slabwood-prod-*", "arn:aws:logs:${local.regional}:log-group:/aws/apigateway/slabwood-prod-*", "arn:aws:logs:${local.regional}:log-group:/aws/vendedlogs/slabwood-prod-*"] },
      { Sid = "OriginKeyOnly", Effect = "Allow", Resource = "arn:aws:ssm:${local.regional}:parameter/slabwood/prod/origin-key", Action = ["ssm:GetParameter", "ssm:PutParameter", "ssm:AddTagsToResource"] },
      { Sid = "Lists", Effect = "Allow", Resource = "*", Action = ["sts:GetCallerIdentity", "logs:DescribeLogGroups", "cloudwatch:DescribeAlarms", "lambda:GetAccountSettings", "dynamodb:ListTables", "dynamodb:DescribeLimits",
        # API Gateway needs these to be allowed to write its access log
      "logs:CreateLogDelivery", "logs:GetLogDelivery", "logs:UpdateLogDelivery", "logs:ListLogDeliveries", "logs:DescribeResourcePolicies", "logs:PutResourcePolicy"] },
      { Sid = "Roles", Effect = "Allow", Resource = "${local.iam}:role/slabwood-prod-*"
      Action = ["iam:GetRole", "iam:GetRolePolicy", "iam:ListRolePolicies", "iam:ListAttachedRolePolicies", "iam:ListInstanceProfilesForRole", "iam:ListRoleTags", "iam:TagRole", "iam:UntagRole", "iam:UpdateRole", "iam:UpdateAssumeRolePolicy", "iam:DeleteRole"] },
      { Sid = "RolesInsideTheLimit", Effect = "Allow", Resource = "${local.iam}:role/slabwood-prod-*", Action = ["iam:CreateRole", "iam:PutRolePolicy", "iam:DeleteRolePolicy", "iam:PutRolePermissionsBoundary"]
      Condition = { StringEquals = { "iam:PermissionsBoundary" = aws_iam_policy.boundary.arn } } },
      { Sid = "GiveRolesToFunctions", Effect = "Allow", Resource = "${local.iam}:role/slabwood-prod-*", Action = "iam:PassRole", Condition = { StringEquals = { "iam:PassedToService" = "lambda.amazonaws.com" } } },
    ]
  })
}

resource "aws_iam_policy" "edge" {
  name = "slabwood-deploy-edge"
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      { Sid = "CreateApi", Effect = "Allow", Resource = "arn:aws:apigateway:${local.region}::/apis", Action = "apigateway:POST", Condition = { StringEquals = { "aws:RequestTag/app" = "slabwood" } } },
      { Sid = "Apis", Effect = "Allow", Resource = ["arn:aws:apigateway:${local.region}::/apis/*", "arn:aws:apigateway:${local.region}::/tags/*"], Action = ["apigateway:GET", "apigateway:POST", "apigateway:PUT", "apigateway:PATCH", "apigateway:DELETE"] },
      { Sid = "TagNewStage", Effect = "Allow", Resource = "arn:aws:apigateway:${local.region}::/apis/*/stages", Action = "apigateway:TagResource", Condition = { StringEquals = { "aws:RequestTag/app" = "slabwood" } } },
      { Sid = "ListApis", Effect = "Allow", Resource = "arn:aws:apigateway:${local.region}::/apis", Action = "apigateway:GET" },
      { Sid = "CreateDistribution", Effect = "Allow", Resource = "*", Action = "cloudfront:CreateDistribution", Condition = { StringEquals = { "aws:RequestTag/app" = "slabwood" } } },
      { Sid = "CreateParts", Effect = "Allow", Resource = "*", Action = ["cloudfront:CreateFunction", "cloudfront:CreateKeyValueStore", "cloudfront:CreateOriginAccessControl", "cloudfront:CreateCachePolicy", "cloudfront:CreateOriginRequestPolicy", "cloudfront:CreateResponseHeadersPolicy", "cloudfront:List*"] },
      { Sid    = "Edge", Effect = "Allow"
        Action = ["cloudfront:*Distribution*", "cloudfront:*Invalidation*", "cloudfront:*Function*", "cloudfront:*KeyValueStore*", "cloudfront:*OriginAccessControl*", "cloudfront:*CachePolicy*", "cloudfront:*OriginRequestPolicy*", "cloudfront:*ResponseHeadersPolicy*", "cloudfront:TagResource", "cloudfront:UntagResource"]
      Resource = concat(["arn:aws:cloudfront::${local.account}:function/slabwood-prod-*"], [for k in ["distribution", "key-value-store", "origin-access-control", "cache-policy", "origin-request-policy", "response-headers-policy"] : "arn:aws:cloudfront::${local.account}:${k}/*"]) },
      { Sid = "ReadAwsOwnPolicies", Effect = "Allow", Resource = "*", Action = ["cloudfront:GetCachePolicy", "cloudfront:GetOriginRequestPolicy", "cloudfront:GetResponseHeadersPolicy"] },
      { Sid = "EdgeValues", Effect = "Allow", Resource = "arn:aws:cloudfront::${local.account}:key-value-store/*", Action = "cloudfront-keyvaluestore:*" },
      { Sid = "NewCertificate", Effect = "Allow", Resource = "*", Action = ["acm:RequestCertificate", "acm:AddTagsToCertificate"], Condition = { StringEquals = { "aws:RequestTag/app" = "slabwood" } } },
      { Sid = "Certificates", Effect = "Allow", Resource = "arn:aws:acm:us-east-1:${local.account}:certificate/*", Action = ["acm:DescribeCertificate", "acm:ListTagsForCertificate", "acm:DeleteCertificate"], Condition = { StringEquals = { "aws:ResourceTag/app" = "slabwood" } } },
    ]
  })
}

# These win over everything above, also if someone widens the rules by mistake.
resource "aws_iam_policy" "guard" {
  name = "slabwood-deploy-guard"
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      { Sid = "NotItself", Effect = "Deny", Action = "iam:*", Resource = ["${local.iam}:role/slabwood-deploy", "${local.iam}:policy/slabwood-*"] },
      { Sid = "NoRolesOutsideTheLimit", Effect = "Deny", Resource = "*", Action = ["iam:CreateRole", "iam:PutRolePolicy", "iam:DeleteRolePolicy", "iam:AttachRolePolicy", "iam:PutRolePermissionsBoundary"]
      Condition = { StringNotEquals = { "iam:PermissionsBoundary" = aws_iam_policy.boundary.arn } } },
      { Sid = "NoIdentities", Effect = "Deny", Resource = "*", Action = ["iam:DeleteRolePermissionsBoundary", "iam:*User*", "iam:*Group*", "iam:*AccessKey*", "iam:*LoginProfile*", "iam:*OpenIDConnectProvider*", "iam:*SAMLProvider*", "sts:Assume*"] },
      { Sid = "NoCustomerData", Effect = "Deny", Resource = ["arn:aws:dynamodb:${local.regional}:table/slabwood-prod", "arn:aws:dynamodb:${local.regional}:table/slabwood-prod/*"]
      Action = ["dynamodb:*Item*", "dynamodb:Query", "dynamodb:Scan", "dynamodb:PartiQL*", "dynamodb:GetRecords", "dynamodb:ExportTableToPointInTime", "dynamodb:PutResourcePolicy", "dynamodb:DeleteTable"] },
      { Sid = "NoCustomerPictures", Effect = "Deny", Resource = "arn:aws:s3:::slabwood-prod-uploads*/*", Action = ["s3:GetObject*", "s3:PutObject*", "s3:DeleteObject*"] },
      { Sid = "NoSecretsButTheOriginKey", Effect = "Deny", NotResource = "arn:aws:ssm:${local.regional}:parameter/slabwood/prod/origin-key", Action = ["ssm:GetParameter*", "ssm:PutParameter", "ssm:DeleteParameter*"] },
      { Sid = "NoLogContents", Effect = "Deny", Resource = "*", Action = ["logs:GetLogEvents", "logs:FilterLogEvents", "logs:StartQuery", "logs:PutSubscriptionFilter"] },
      { Sid = "NoOpenFunctionAddresses", Effect = "Deny", Resource = "*", Action = ["lambda:CreateFunctionUrlConfig", "lambda:UpdateFunctionUrlConfig"] },
      { Sid = "OnlyAwsMayCallFunctions", Effect = "Deny", Resource = "*", Action = "lambda:AddPermission", Condition = { StringNotEquals = { "lambda:Principal" = ["apigateway.amazonaws.com", "events.amazonaws.com"] } } },
      { Sid = "NotOtherDistributions", Effect = "Deny", Resource = "arn:aws:cloudfront::${local.account}:distribution/*", Action = "cloudfront:*", Condition = { StringNotEquals = { "aws:ResourceTag/app" = "slabwood" } } },
      { Sid = "NotOtherApis", Effect = "Deny", Resource = ["arn:aws:apigateway:${local.region}::/apis/??????????", "arn:aws:apigateway:${local.region}::/apis/*/stages/*"], Action = "apigateway:*", Condition = { StringNotEquals = { "aws:ResourceTag/app" = "slabwood" } } },
      { Sid = "NotPartsOfOtherApis", Effect = "Deny", Resource = "arn:aws:apigateway:${local.region}::/apis/*/*", Action = "apigateway:*", Condition = { Null = { "aws:ResourceTag/app" = "false" }, StringNotEquals = { "aws:ResourceTag/app" = "slabwood" } } },
      # New APIs and stages may get the tag. "$${*}" is a literal star, which AWS uses for an API that has no id yet.
      { Sid = "NoClaimingOtherApis", Effect = "Deny", Action = "apigateway:*", Condition = { "ForAnyValue:StringEquals" = { "aws:TagKeys" = ["app"] } }
      NotResource = ["arn:aws:apigateway:${local.region}::/apis", "arn:aws:apigateway:${local.region}::/apis/*/stages", "arn:aws:apigateway:${local.region}::/tags/*%2Fapis%2F$${*}"] },
    ]
  })
}

output "role_arn" { value = aws_iam_role.deploy.arn }
output "state_bucket" { value = aws_s3_bucket.state.bucket }
