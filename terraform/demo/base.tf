# Everything that must survive a demo teardown comes from the base layer.
data "terraform_remote_state" "base" {
  backend = "local"
  config = {
    path = "${path.module}/../base/terraform.tfstate"
  }
}

locals {
  base   = data.terraform_remote_state.base.outputs
  name   = local.base.name
  region = local.base.region
}

# The default VPC, as on the hand-built stack. Its subnets are public, so nodes reach GitHub,
# Anthropic, SQS, and S3 without a NAT gateway, and Railway can reach RDS.
data "aws_vpc" "default" {
  default = true
}

data "aws_subnets" "default" {
  filter {
    name   = "vpc-id"
    values = [data.aws_vpc.default.id]
  }
  filter {
    name   = "default-for-az"
    values = ["true"]
  }
}
