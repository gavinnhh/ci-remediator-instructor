import json
import socket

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


def test_failure_is_logged(caplog) -> None:
    with caplog.at_level("INFO", logger="ci_remediator"):
        response = client.post("/webhook", json=FAILURE)
    assert response.status_code == 200
    assert response.json() == {"accepted": True}
    record = json.loads(caplog.records[-1].message)
    assert record["full_name"] == "acme/app"
    assert record["github_run_id"] == 123
    assert record["head_sha"] == "abc123"
    assert record["head_branch"] == "main"
    assert record["html_url"].endswith("/123")
    assert record["workflow_path"] == ".github/workflows/ci.yml"
    assert record["conclusion"] == "failure"
    assert "clone_url" not in record
    assert "logs_url" not in record


def test_timed_out_and_startup_failure_are_accepted() -> None:
    for conclusion in ("timed_out", "startup_failure"):
        body = json.loads(json.dumps(FAILURE))
        body["workflow_run"]["conclusion"] = conclusion
        response = client.post("/webhook", json=body)
        assert response.status_code == 200
        assert response.json() == {"accepted": True}


def test_success_is_not_a_job(caplog) -> None:
    body = json.loads(json.dumps(FAILURE))
    body["workflow_run"]["conclusion"] = "success"
    with caplog.at_level("INFO", logger="ci_remediator"):
        response = client.post("/webhook", json=body)
    assert response.status_code == 200
    assert response.json() == {"accepted": True}
    assert caplog.records == []


def test_push_event_is_accepted_without_work(caplog) -> None:
    with caplog.at_level("INFO", logger="ci_remediator"):
        response = client.post("/webhook", json={"action": "push"})
    assert response.status_code == 200
    assert response.json() == {"accepted": True}
    assert caplog.records == []


def test_webhook_does_not_open_a_socket(monkeypatch) -> None:
    def refuse_connect(self, address):  # noqa: ANN001
        raise AssertionError(f"unexpected network call to {address}")

    monkeypatch.setattr(socket.socket, "connect", refuse_connect)
    response = client.post("/webhook", json=FAILURE)
    assert response.status_code == 200
