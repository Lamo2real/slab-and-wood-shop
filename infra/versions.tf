terraform {
  required_version = "~> 1.15"

  required_providers {
    aws = {
      source  = "hashicorp/aws"
      version = "~> 6.75"
    }
  }

  # The bucket is given at init: terraform init -backend-config="bucket=<state bucket>"
  backend "s3" {
    key          = "site/prod.tfstate"
    region       = "eu-north-1"
    encrypt      = true
    use_lockfile = true
  }
}

provider "aws" {
  region = local.region

  # Stops at once if someone runs this with the keys of another account.
  allowed_account_ids = [local.account]

  # The account is shared. The deploy role may only touch things that carry this tag.
  default_tags {
    tags = { app = "slabwood" }
  }
}
