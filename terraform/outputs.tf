# Each output fills one placeholder. README section "Terraform" maps them.

output "region" {
  value = var.region
}

output "sqs_queue_url" {
  description = "SQS_QUEUE_URL for Railway, the worker Secret, and the GitHub variable."
  value       = aws_sqs_queue.jobs.url
}

output "sqs_dlq_url" {
  value = aws_sqs_queue.dlq.url
}

output "s3_bucket" {
  description = "AWS_S3_BUCKET for the worker Secret."
  value       = aws_s3_bucket.logs.bucket
}

output "ecr_repository" {
  description = "ECR_REPOSITORY GitHub variable."
  value       = aws_ecr_repository.worker.name
}

output "eks_cluster_name" {
  description = "EKS_CLUSTER_NAME GitHub variable. Setting it turns on the deploy job."
  value       = module.eks.cluster_name
}

output "github_deploy_role_arn" {
  description = "AWS_ROLE_ARN GitHub variable."
  value       = aws_iam_role.github_deploy.arn
}

output "worker_role_arn" {
  description = "WORKER_ROLE_ARN GitHub variable. Goes on the worker ServiceAccount."
  value       = module.worker_irsa.iam_role_arn
}

output "api_iam_user" {
  description = "Create an access key for this user in the console. Put it on Railway."
  value       = aws_iam_user.api.name
}

output "database_url" {
  description = "DATABASE_URL for Railway and the worker Secret. terraform output -raw database_url"
  value       = "postgresql://ci:${random_password.db.result}@${aws_db_instance.db.endpoint}/ci_remediator"
  sensitive   = true
}
