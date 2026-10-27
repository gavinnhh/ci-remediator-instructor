import json

import boto3

from app.runs import get_run, persist_run, set_log_s3_key
from app.s3 import logs_key
from worker.sqs_worker import poll_once


def _body(run_id: str, github_run_id: int) -> dict:
    return {
        "run_id": run_id,
        "full_name": "acme/app",
        "clone_url": "https://github.com/acme/app.git",
        "github_run_id": github_run_id,
        "head_sha": "abc",
        "head_branch": "main",
        "workflow_path": ".github/workflows/ci.yml",
        "conclusion": "failure",
        "logs_url": "https://api.github.com/repos/acme/app/actions/runs/1/logs",
    }


def _isolated_queue(monkeypatch, name: str):
    monkeypatch.setenv("AWS_S3_BUCKET", "ci-remediator-logs")
    monkeypatch.setenv("GITHUB_TOKEN", "test-token")
    monkeypatch.setenv("AWS_REGION", "us-east-1")
    sqs = boto3.client("sqs", region_name="us-east-1")
    s3 = boto3.client("s3", region_name="us-east-1")
    url = sqs.create_queue(QueueName=name)["QueueUrl"]
    monkeypatch.setenv("SQS_QUEUE_URL", url)
    try:
        s3.create_bucket(Bucket="ci-remediator-logs")
    except Exception:
        pass
    return sqs, s3, url


def test_worker_archives_before_the_graph_and_drops_logs_url(monkeypatch, capsys) -> None:
    sqs, s3, url = _isolated_queue(monkeypatch, "worker-archive")
    row = persist_run(
        {
            "full_name": "acme/app",
            "github_run_id": 601,
            "clone_url": "https://github.com/acme/app.git",
            "head_sha": "abc",
            "logs_url": "https://api.github.com/repos/acme/app/actions/runs/601/logs",
        }
    )
    seen = {}

    def invoke(state):
        seen["state"] = dict(state)
        return state

    monkeypatch.setattr("worker.logs.fetch_logs", lambda logs_url: b"zip-bytes")
    monkeypatch.setattr("worker.sqs_worker.graph.invoke", invoke)
    sqs.send_message(QueueUrl=url, MessageBody=json.dumps(_body(row["run_id"], 601)))
    poll_once()
    assert "logs_url" not in seen["state"]
    assert seen["state"]["log_s3_key"] == logs_key("acme/app", 601)
    stored = s3.get_object(Bucket="ci-remediator-logs", Key=seen["state"]["log_s3_key"])
    assert stored["Body"].read() == b"zip-bytes"
    assert get_run(row["run_id"])["log_s3_key"] == seen["state"]["log_s3_key"]
    attrs = sqs.get_queue_attributes(QueueUrl=url, AttributeNames=["All"])["Attributes"]
    assert attrs["ApproximateNumberOfMessages"] == "0"
    assert attrs["ApproximateNumberOfMessagesNotVisible"] == "0"
    lines = capsys.readouterr().out.splitlines()
    assert lines == [
        "run 601: received acme/app",
        "run 601: logs archived to S3 at runs/acme/app/601/logs.zip",
        "run 601: done, message deleted",
    ]
    assert not any("test-token" in line for line in lines)


def test_worker_skips_download_when_the_zip_is_already_stored(monkeypatch) -> None:
    sqs, _, url = _isolated_queue(monkeypatch, "worker-skip")
    row = persist_run({"full_name": "acme/app", "github_run_id": 602, "clone_url": "https://github.com/acme/app.git"})
    set_log_s3_key(row["run_id"], "runs/acme/app/602/logs.zip")

    def fetch_logs(logs_url: str) -> bytes:
        raise AssertionError(logs_url)

    monkeypatch.setattr("worker.logs.fetch_logs", fetch_logs)
    monkeypatch.setattr("worker.sqs_worker.graph.invoke", lambda state: state)
    sqs.send_message(QueueUrl=url, MessageBody=json.dumps(_body(row["run_id"], 602)))
    poll_once()


def test_worker_keeps_the_message_when_the_graph_raises(monkeypatch, capsys) -> None:
    sqs, _, url = _isolated_queue(monkeypatch, "worker-fail")
    row = persist_run({"full_name": "acme/app", "github_run_id": 603, "clone_url": "https://github.com/acme/app.git"})

    def explode(state):
        raise RuntimeError("graph down")

    monkeypatch.setattr("worker.logs.fetch_logs", lambda logs_url: b"zip-bytes")
    monkeypatch.setattr("worker.sqs_worker.graph.invoke", explode)
    sqs.send_message(QueueUrl=url, MessageBody=json.dumps(_body(row["run_id"], 603)))
    poll_once()
    attrs = sqs.get_queue_attributes(QueueUrl=url, AttributeNames=["All"])["Attributes"]
    assert attrs["ApproximateNumberOfMessagesNotVisible"] == "1"
    out = capsys.readouterr().out
    assert "WARNING: run 603: worker left the message on the queue: graph down" in out
    assert "done, message deleted" not in out
