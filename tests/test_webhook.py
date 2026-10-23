import json
import socket
import uuid
from pathlib import Path

from fastapi.testclient import TestClient

from app.main import app

client = TestClient(app)

FAILURE = {
    "action": "completed",
    "workflow_run": {
        "id": 123,
        "head_sha": "abc123",
        "head_branch": "main",
        "conclusion": "failure",
        "html_url": "https://github.com/acme/app/actions/runs/123",
        "path": ".github/workflows/ci.yml",
        "logs_url": "https://api.github.com/repos/acme/app/actions/runs/123/logs",
    },
    "repository": {
        "full_name": "acme/app",
        "clone_url": "https://github.com/acme/app.git",
    },
}


def test_empty_object_is_accepted() -> None:
    response = client.post("/webhook", json={})
    assert response.status_code == 200
    assert response.json() == {"accepted": True}


def test_empty_body_is_accepted() -> None:
    response = client.post("/webhook", content=b"", headers={"content-type": "application/json"})
    assert response.status_code == 200
    assert response.json() == {"accepted": True}


def test_failure_is_logged(capsys) -> None:
    response = client.post("/webhook", json=FAILURE)
    assert response.status_code == 200
    assert response.json() == {"accepted": True}
    record = json.loads(capsys.readouterr().out.strip())
    uuid.UUID(record["run_id"])
    assert record["full_name"] == "acme/app"
    assert record["clone_url"] == "https://github.com/acme/app.git"
    assert record["github_run_id"] == 123
    assert record["head_sha"] == "abc123"
    assert record["head_branch"] == "main"
    assert record["html_url"].endswith("/123")
    assert record["workflow_path"] == ".github/workflows/ci.yml"
    assert record["conclusion"] == "failure"
    assert record["logs_url"].endswith("/logs")
    assert "status" not in record


def test_timed_out_and_startup_failure_are_accepted() -> None:
    for github_run_id, conclusion in ((201, "timed_out"), (202, "startup_failure")):
        body = json.loads(json.dumps(FAILURE))
        body["workflow_run"]["id"] = github_run_id
        body["workflow_run"]["conclusion"] = conclusion
        response = client.post("/webhook", json=body)
        assert response.status_code == 200
        assert response.json() == {"accepted": True}


def test_success_is_not_a_job(capsys) -> None:
    body = json.loads(json.dumps(FAILURE))
    body["workflow_run"]["conclusion"] = "success"
    response = client.post("/webhook", json=body)
    assert response.status_code == 200
    assert response.json() == {"accepted": True}
    assert capsys.readouterr().out == ""


def test_push_event_is_accepted_without_work(capsys) -> None:
    response = client.post("/webhook", json={"action": "push"})
    assert response.status_code == 200
    assert response.json() == {"accepted": True}
    assert capsys.readouterr().out == ""


def test_saved_failure_parses_clone_inputs_and_logs_url(capsys) -> None:
    example = Path(__file__).resolve().parents[1] / "examples" / "workflow_run.completed.failure.json"
    payload = json.loads(example.read_text())
    response = client.post("/webhook", json=payload)
    assert response.status_code == 200
    record = json.loads(capsys.readouterr().out.strip())
    uuid.UUID(record["run_id"])
    assert record["full_name"] == "gavinnhh/agent-demo-inventory"
    assert record["clone_url"] == payload["repository"]["clone_url"]
    assert record["head_sha"] == "01d6c7367f01dd68bf83418f6ace0b87d83e2438"
    assert record["logs_url"] == payload["workflow_run"]["logs_url"]


def test_repeat_delivery_does_not_enqueue_again(capsys) -> None:
    body = json.loads(json.dumps(FAILURE))
    body["workflow_run"]["id"] = 999
    first = client.post("/webhook", json=body)
    second = client.post("/webhook", json=body)
    assert first.status_code == 200
    assert second.status_code == 200
    lines = [line for line in capsys.readouterr().out.splitlines() if line.strip()]
    assert len(lines) == 1


def test_missing_queue_url_warns_and_returns_200(monkeypatch, capsys) -> None:
    monkeypatch.delenv("SQS_QUEUE_URL", raising=False)
    body = json.loads(json.dumps(FAILURE))
    body["workflow_run"]["id"] = 303
    response = client.post("/webhook", json=body)
    assert response.status_code == 200
    assert response.json() == {"accepted": True}
    out = capsys.readouterr().out
    assert "WARNING: SQS_QUEUE_URL is not set; message was not sent" in out
    record = json.loads(out.strip().splitlines()[-1])
    assert record["github_run_id"] == 303
    assert "status" not in record


def test_database_failure_warns_and_does_not_enqueue(monkeypatch, capsys) -> None:
    def explode(run: dict) -> dict:
        raise RuntimeError("rds down")

    monkeypatch.setattr("app.main.persist_run", explode)
    response = client.post("/webhook", json=FAILURE)
    assert response.status_code == 200
    assert response.json() == {"accepted": True}
    out = capsys.readouterr().out
    assert "WARNING: persist failed; event accepted and not stored: rds down" in out
    assert not any(line.startswith("{") for line in out.splitlines())


def test_enqueue_failure_warns_and_a_later_delivery_sends(monkeypatch, capsys) -> None:
    from app.main import enqueue_run as real

    calls = {"n": 0}

    def flaky(row: dict) -> str:
        calls["n"] += 1
        if calls["n"] == 1:
            raise RuntimeError("sqs down")
        return real(row)

    monkeypatch.setattr("app.main.enqueue_run", flaky)
    body = json.loads(json.dumps(FAILURE))
    body["workflow_run"]["id"] = 404
    first = client.post("/webhook", json=body)
    second = client.post("/webhook", json=body)
    assert first.status_code == 200
    assert second.status_code == 200
    out = capsys.readouterr().out
    assert "WARNING: SendMessage failed; event accepted and not queued: sqs down" in out
    json_lines = [line for line in out.splitlines() if line.startswith("{")]
    assert len(json_lines) == 1


def test_webhook_does_not_open_a_socket(monkeypatch) -> None:
    def refuse_connect(self, address):  # noqa: ANN001
        raise AssertionError(f"unexpected network call to {address}")

    monkeypatch.setattr(socket.socket, "connect", refuse_connect)
    response = client.post("/webhook", json=FAILURE)
    assert response.status_code == 200
