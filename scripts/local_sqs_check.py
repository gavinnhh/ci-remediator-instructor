"""Post the saved failure and print the message ElasticMQ received.

The queue must already be up. README section "Local SQS" starts and
removes the container. pytest does not run this file. It uses moto.
"""

import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from fastapi.testclient import TestClient

from app.db import init_db
from app.main import app
from app.sqs import client, queue_url

EXAMPLE = ROOT / "examples" / "workflow_run.completed.failure.json"


def ensure_queue() -> str:
    url = queue_url()
    if not url:
        raise SystemExit("SQS_QUEUE_URL is not set")
    name = url.rstrip("/").split("/")[-1]
    # Local ElasticMQ starts empty. create_queue is a no-op when it exists.
    if os.environ.get("SQS_ENDPOINT_URL", "").strip():
        client().create_queue(QueueName=name)
    return url


def main() -> None:
    url = ensure_queue()
    init_db()
    payload = json.loads(EXAMPLE.read_text())
    http = TestClient(app)
    first = http.post("/webhook", json=payload)
    second = http.post("/webhook", json=payload)
    print("first", first.status_code, first.json())
    print("second", second.status_code, second.json())
    received = client().receive_message(
        QueueUrl=url, MaxNumberOfMessages=10, WaitTimeSeconds=1
    )
    messages = received.get("Messages", [])
    print("message_count", len(messages))
    for message in messages:
        print(message["Body"])


if __name__ == "__main__":
    main()
