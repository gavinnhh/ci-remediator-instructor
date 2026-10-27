resource "helm_release" "keda" {
  name             = "keda"
  repository       = "https://kedacore.github.io/charts"
  chart            = "keda"
  version          = "2.16.1"
  namespace        = "keda"
  create_namespace = true

  # The operator assumes the KEDA role. k8s/worker-scaledobject.yaml uses podIdentity provider aws.
  values = [yamlencode({
    podIdentity = {
      aws = {
        irsa = {
          enabled = true
          roleArn = module.keda_irsa.iam_role_arn
        }
      }
    }
  })]

  depends_on = [module.eks]
}
