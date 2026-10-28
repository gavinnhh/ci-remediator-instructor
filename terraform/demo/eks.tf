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

  # Auto Mode, as on the hand-built cluster: AWS adds a node when Pods are Pending and removes it
  # when idle. That is the second half of autoscaling, after KEDA adds Pods.
  # The worker image is amd64 only, and general-purpose runs amd64.
  cluster_compute_config = {
    enabled    = true
    node_pools = ["general-purpose"]
  }

  # The OIDC provider for IRSA: the worker and KEDA get AWS access from their ServiceAccounts.
  enable_irsa = true
}
