data "aws_caller_identity" "current" {}

module "eks" {
  source  = "terraform-aws-modules/eks/aws"
  version = "~> 20.37"

  cluster_name    = local.name
  cluster_version = var.kubernetes_version

  vpc_id     = data.aws_vpc.default.id
  subnet_ids = data.aws_subnets.default.ids

  # kubectl from a laptop.
  cluster_endpoint_public_access = true

  # Whoever runs apply is admin on the cluster, so kubectl works without a manual access entry.
  enable_cluster_creator_admin_permissions = true

  # The AWS console is signed in as root, not as the user that runs apply. Without this entry
  # the EKS console shows "Unauthorized" instead of Pods.
  access_entries = {
    console = {
      principal_arn = "arn:aws:iam::${data.aws_caller_identity.current.account_id}:root"
      policy_associations = {
        admin = {
          policy_arn   = "arn:aws:eks::aws:cluster-access-policy/AmazonEKSClusterAdminPolicy"
          access_scope = { type = "cluster" }
        }
      }
    }
  }

  # Auto Mode, as on the hand-built cluster: AWS adds a node when Pods are Pending and removes it
  # when idle. That is the second half of autoscaling, after KEDA adds Pods.
  # The worker image is amd64 only, and general-purpose runs amd64.
  cluster_compute_config = {
    enabled    = true
    node_pools = ["general-purpose"]
  }

  # The OIDC provider for IRSA: the worker and KEDA get AWS access from their ServiceAccounts.
  enable_irsa = true

  # EKS already encrypts Secrets with an AWS-owned key. The module's own KMS key costs money and
  # lingers 30 days after each destroy. Enabling it later replaces the cluster.
  create_kms_key            = false
  cluster_encryption_config = {}
}
