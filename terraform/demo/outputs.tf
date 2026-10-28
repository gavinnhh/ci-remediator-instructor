# scripts/demo-up.sh reads these. Base values are passed through so the script asks one place.

output "region" {
  value = local.region
}

output "cluster_name" {
  value = module.eks.cluster_name
}

output "worker_role_arn" {
  description = "Goes on the ci-remediator-worker ServiceAccount."
  value       = module.worker_irsa.iam_role_arn
}

output "keda_role_arn" {
  description = "Goes on the keda-operator ServiceAccount."
  value       = module.keda_irsa.iam_role_arn
}

output "database_url" {
  description = "DATABASE_URL for Railway and the worker Secret. Same value after every apply."
  value       = "postgresql://ci:${local.base.db_password}@${aws_db_instance.db.endpoint}/ci_remediator"
  sensitive   = true
}

output "sqs_queue_url" {
  value = local.base.sqs_queue_url
}

output "s3_bucket" {
  value = local.base.s3_bucket
}

output "ecr_repository_url" {
  value = local.base.ecr_repository_url
}
