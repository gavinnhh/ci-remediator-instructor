import json
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from app.db import database_url, init_db
from app.runs import persist_run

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


def enqueue_run(row: dict) -> None:
    """Print the SQS body until a queue exists. status stays on the row, not here."""
    message = {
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
    # flush so the line shows up in Railway Deploy Logs before the process buffers it.
    print(json.dumps(message), flush=True)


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
    except Exception:
        # 500 makes GitHub retry. A 200 here would drop the failure.
        return JSONResponse({"accepted": False}, status_code=500)

    # created is false when this GitHub run id was already stored. Do not enqueue twice.
    if row.pop("created"):
        enqueue_run(row)
    return {"accepted": True}
