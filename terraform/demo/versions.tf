terraform {
  required_version = ">= 1.6"

  required_providers {
    aws = {
      source  = "hashicorp/aws"
      version = "~> 5.95" # the EKS module needs >= 5.95, < 6
    }
  }

  # Local state, separate from the base layer, so destroying this one leaves the base alone.
}

provider "aws" {
  region = local.region

  default_tags {
    tags = {
      Project = local.name
      Layer   = "demo"
    }
  }
}
