# terraform/demo reads all of these through terraform_remote_state.

output "name" {
  value = var.name
}

output "region" {
  value = var.region
}

output "sqs_queue_url" {
  description = "SQS_QUEUE_URL for Railway and the worker Secret."
  value       = aws_sqs_queue.jobs.url
}

output "sqs_dlq_url" {
  description = "Not read by the code. Check it when jobs go missing."
  value       = aws_sqs_queue.dlq.url
}

output "s3_bucket" {
  description = "AWS_S3_BUCKET for the worker Secret."
  value       = aws_s3_bucket.logs.bucket
}

output "ecr_repository_url" {
  description = "Push the worker image here."
  value       = aws_ecr_repository.worker.repository_url
}

output "worker_policy_arn" {
  value = aws_iam_policy.worker.arn
}

output "keda_policy_arn" {
  value = aws_iam_policy.keda.arn
}

output "api_iam_user" {
  value = aws_iam_user.api.name
}

output "api_access_key_id" {
  description = "AWS_ACCESS_KEY_ID for Railway."
  value       = aws_iam_access_key.api.id
}

output "api_secret_access_key" {
  description = "AWS_SECRET_ACCESS_KEY for Railway."
  value       = aws_iam_access_key.api.secret
  sensitive   = true
}

output "db_password" {
  value     = random_password.db.result
  sensitive = true
}
