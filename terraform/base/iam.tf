# Policies live here so their ARNs never change. The roles that use them are in terraform/demo,
# because a role for a ServiceAccount needs the cluster's OIDC provider.

resource "aws_iam_policy" "worker" {
  name = "${var.name}-worker"

  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Effect = "Allow"
        Action = [
          "sqs:ReceiveMessage",
          "sqs:DeleteMessage",
          "sqs:ChangeMessageVisibility",
          "sqs:GetQueueAttributes",
        ]
        Resource = aws_sqs_queue.jobs.arn
      },
      {
        Effect   = "Allow"
        Action   = ["s3:GetObject", "s3:PutObject"]
        Resource = "${aws_s3_bucket.logs.arn}/runs/*"
      },
    ]
  })
}

# KEDA reads the queue depth. It never receives or deletes messages.
resource "aws_iam_policy" "keda" {
  name = "${var.name}-keda"

  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect   = "Allow"
      Action   = "sqs:GetQueueAttributes"
      Resource = aws_sqs_queue.jobs.arn
    }]
  })
}

# Railway runs outside AWS, so it cannot use a role. It gets an IAM user limited to SendMessage.
# Create its access key once in the console so the secret is not written to Terraform state.
resource "aws_iam_user" "api" {
  name = "${var.name}-api"

  # Lets a full teardown delete the user along with that console-created key.
  force_destroy = true
}

resource "aws_iam_user_policy" "api" {
  name = "send-message"
  user = aws_iam_user.api.name

  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect   = "Allow"
      Action   = "sqs:SendMessage"
      Resource = aws_sqs_queue.jobs.arn
    }]
  })
}

# Kept here, not with RDS, so a recreated database gets the same password and DATABASE_URL
# on Railway stays valid.
resource "random_password" "db" {
  length  = 32
  special = false # avoids URL-escaping it inside DATABASE_URL
}
