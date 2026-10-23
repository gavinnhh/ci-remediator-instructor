import os

os.environ["DATABASE_URL"] = "sqlite:///:memory:"
os.environ["AWS_REGION"] = "us-east-1"
os.environ["AWS_DEFAULT_REGION"] = "us-east-1"
os.environ["AWS_ACCESS_KEY_ID"] = "test"
os.environ["AWS_SECRET_ACCESS_KEY"] = "test"
# A local ElasticMQ shell export must not override the moto queue.
os.environ.pop("SQS_ENDPOINT_URL", None)

from moto import mock_aws

_aws = mock_aws()
_aws.start()

import boto3

_sqs = boto3.client("sqs", region_name="us-east-1")
os.environ["SQS_QUEUE_URL"] = _sqs.create_queue(QueueName="ci-remediator")["QueueUrl"]

from app.db import init_db, reset_engine

reset_engine()
init_db()
