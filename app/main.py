import json
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request

from app.db import database_url, init_db
from app.runs import mark_enqueued, persist_run
from app.sqs import queue_url, send_message

ACCEPTED_CONCLUSIONS = {"failure", "timed_out", "startup_failure"}


@asynccontextmanager
async def lifespan(app: FastAPI):
    # /health must answer before DATABASE_URL is set. Tables are created once it is.
    if database_url():
        init_db()
    yield


app = FastAPI(title="ci-remediator", lifespan=lifespan)


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}


def extract_run(payload: dict) -> dict | None:
    # None means this delivery is not a job: ping, requested, in_progress, success.
    if payload.get("action") != "completed":
        return None

    run = payload.get("workflow_run") or {}
    if not isinstance(run, dict):
        return None

    conclusion = run.get("conclusion")
    if conclusion not in ACCEPTED_CONCLUSIONS:
        return None

    repository = payload.get("repository") or {}
    if not isinstance(repository, dict):
        repository = {}

    # full_name identifies the repo. clone_url is what the worker git-clones.
    # html_url is the Actions page, not the git remote.
    return {
        "full_name": repository.get("full_name"),
        "clone_url": repository.get("clone_url"),
        "github_run_id": run.get("id"),
        "head_sha": run.get("head_sha"),
        "head_branch": run.get("head_branch"),
        "html_url": run.get("html_url"),
        "workflow_path": run.get("path"),
        "conclusion": conclusion,
        "logs_url": run.get("logs_url"),
    }


def queue_body(row: dict) -> dict:
    """What the worker needs. status and sqs_message_id stay on the row."""
    return {
        "run_id": row["run_id"],
        "full_name": row["full_name"],
        "clone_url": row["clone_url"],
        "github_run_id": row["github_run_id"],
        "head_sha": row["head_sha"],
        "head_branch": row["head_branch"],
        "html_url": row["html_url"],
        "workflow_path": row["workflow_path"],
        "conclusion": row["conclusion"],
        "logs_url": row["logs_url"],
    }


def enqueue_run(row: dict) -> str | None:
    """SendMessage when a queue URL is set. Print the body either way.

    An empty SQS_QUEUE_URL is the deploy before the queue exists. Returning
    None keeps the webhook at 200. A URL that is set and then fails still
    raises. The webhook prints a warning and returns 200. GitHub already
    delivered the event.
    """
    body = json.dumps(queue_body(row))
    if not queue_url():
        print("WARNING: SQS_QUEUE_URL is not set; message was not sent", flush=True)
        print(body, flush=True)
        return None
    message_id = send_message(body)
    print(body, flush=True)
    return message_id


@app.post("/webhook")
async def webhook(request: Request) -> dict[str, bool]:
    # A declared body model 422s an empty ping, and GitHub then retries it.
    raw = await request.body()
    if not raw or not raw.strip():
        return {"accepted": True}

    try:
        payload = json.loads(raw)
    except json.JSONDecodeError:
        return {"accepted": True}

    if not isinstance(payload, dict):
        return {"accepted": True}

    run = extract_run(payload)
    if run is None:
        return {"accepted": True}

    try:
        row = persist_run(run)
    except Exception as exc:
        # GitHub already delivered this event. A 500 would make it retry our outage.
        print(f"WARNING: persist failed; event accepted and not stored: {exc}", flush=True)
        return {"accepted": True}

    # Already sent. A GitHub redelivery must not start a second repair.
    if row.get("sqs_message_id"):
        return {"accepted": True}

    try:
        message_id = enqueue_run(row)
        if message_id:
            mark_enqueued(row["run_id"], message_id)
    except Exception as exc:
        # The row is stored. sqs_message_id stays empty, so a later delivery can send.
        print(f"WARNING: SendMessage failed; event accepted and not queued: {exc}", flush=True)
    return {"accepted": True}
