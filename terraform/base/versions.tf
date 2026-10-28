terraform {
  required_version = ">= 1.6"

  required_providers {
    aws = {
      source  = "hashicorp/aws"
      version = "~> 5.95" # same as terraform/demo
    }
    random = {
      source  = "hashicorp/random"
      version = "~> 3.6"
    }
  }

  # Local state. It holds the database password: never commit it, and never delete it while
  # the base layer exists. terraform/demo reads it from ../base/terraform.tfstate.
}

provider "aws" {
  region = var.region

  default_tags {
    tags = {
      Project = var.name
      Layer   = "base"
    }
  }
}
