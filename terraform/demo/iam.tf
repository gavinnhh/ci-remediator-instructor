# Roles for ServiceAccounts (IRSA). No AWS keys in the cluster. The names are fixed, so the ARNs
# are the same after every apply. The policies come from the base layer.

module "worker_irsa" {
  source  = "terraform-aws-modules/iam/aws//modules/iam-role-for-service-accounts-eks"
  version = "~> 5.48"

  role_name = "${local.name}-worker"

  oidc_providers = {
    eks = {
      provider_arn               = module.eks.oidc_provider_arn
      namespace_service_accounts = ["ci-remediator:ci-remediator-worker"]
    }
  }

  role_policy_arns = {
    worker = local.base.worker_policy_arn
  }
}

# demo-up.sh annotates the keda-operator ServiceAccount with this role.
module "keda_irsa" {
  source  = "terraform-aws-modules/iam/aws//modules/iam-role-for-service-accounts-eks"
  version = "~> 5.48"

  role_name = "${local.name}-keda"

  oidc_providers = {
    eks = {
      provider_arn               = module.eks.oidc_provider_arn
      namespace_service_accounts = ["keda:keda-operator"]
    }
  }

  role_policy_arns = {
    keda = local.base.keda_policy_arn
  }
}
