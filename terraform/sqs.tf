resource "aws_sqs_queue" "dlq" {
  name                      = "${var.name}-dlq"
  message_retention_seconds = 1209600 # 14 days, the SQS maximum, to inspect what failed
}

resource "aws_sqs_queue" "jobs" {
  name = var.name

  # Must match VISIBILITY_TIMEOUT in worker/sqs_worker.py. The worker also passes it on
  # ReceiveMessage, so this is the default for any other consumer.
  visibility_timeout_seconds = 5100
  message_retention_seconds  = 345600 # 4 days
  receive_wait_time_seconds  = 20     # long polling, same as the worker

  # Three receives without a delete moves the message to the DLQ instead of looping forever.
  redrive_policy = jsonencode({
    deadLetterTargetArn = aws_sqs_queue.dlq.arn
    maxReceiveCount     = 3
  })
}
