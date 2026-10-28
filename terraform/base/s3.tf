data "aws_caller_identity" "current" {}

resource "aws_s3_bucket" "logs" {
  # Bucket names are global. The account id keeps this one unique.
  bucket = "${var.name}-logs-${data.aws_caller_identity.current.account_id}"

  # A full teardown (demo-down.sh --all) removes the archived logs with the bucket.
  force_destroy = true
}

resource "aws_s3_bucket_public_access_block" "logs" {
  bucket                  = aws_s3_bucket.logs.id
  block_public_acls       = true
  block_public_policy     = true
  ignore_public_acls      = true
  restrict_public_buckets = true
}

resource "aws_s3_bucket_server_side_encryption_configuration" "logs" {
  bucket = aws_s3_bucket.logs.id

  rule {
    apply_server_side_encryption_by_default {
      sse_algorithm = "AES256"
    }
  }
}

resource "aws_s3_bucket_lifecycle_configuration" "logs" {
  bucket = aws_s3_bucket.logs.id

  rule {
    id     = "expire-run-logs"
    status = "Enabled"

    filter {
      prefix = "runs/"
    }

    expiration {
      days = var.log_retention_days
    }
  }
}
