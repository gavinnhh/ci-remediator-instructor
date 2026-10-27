module "eks" {
  source  = "terraform-aws-modules/eks/aws"
  version = "~> 20.31"

  cluster_name    = var.name
  cluster_version = var.kubernetes_version

  vpc_id     = module.vpc.vpc_id
  subnet_ids = module.vpc.private_subnets

  # kubectl from a laptop and from GitHub Actions. Access still requires an access entry.
  cluster_endpoint_public_access = true

  # Whoever runs terraform apply can use kubectl on the new cluster.
  enable_cluster_creator_admin_permissions = true

  # IRSA: Pods assume IAM roles through their ServiceAccount. The worker and KEDA use it.
  enable_irsa = true

  eks_managed_node_groups = {
    workers = {
      instance_types = [var.node_instance_type]
      min_size       = 1
      max_size       = var.node_max_size
      desired_size   = 1
    }
  }

  access_entries = {
    github_deploy = {
      principal_arn = aws_iam_role.github_deploy.arn
      policy_associations = {
        # Cluster scope: the workflow applies a Namespace and reads the KEDA CRD, both
        # cluster-wide. A namespace-scoped policy is refused on both. The IAM trust policy
        # limits who can hold this to pushes on main of one repository.
        cluster = {
          policy_arn = "arn:aws:eks::aws:cluster-access-policy/AmazonEKSClusterAdminPolicy"
          access_scope = {
            type = "cluster"
          }
        }
      }
    }
  }
}
