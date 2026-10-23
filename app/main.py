import json
import logging

from fastapi import FastAPI, Request

logger = logging.getLogger("ci_remediator")

ACCEPTED_CONCLUSIONS = {"failure", "timed_out", "startup_failure"}

app = FastAPI(title="ci-remediator")


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}


@app.post("/webhook")
async def webhook(request: Request) -> dict[str, bool]:
    raw = await request.body()
    if not raw or not raw.strip():
        return {"accepted": True}

    try:
        payload = json.loads(raw)
    except json.JSONDecodeError:
        return {"accepted": True}

    if not isinstance(payload, dict):
        return {"accepted": True}

    if payload.get("action") != "completed":
        return {"accepted": True}

    run = payload.get("workflow_run") or {}
    if not isinstance(run, dict):
        return {"accepted": True}

    conclusion = run.get("conclusion")
    if conclusion not in ACCEPTED_CONCLUSIONS:
        return {"accepted": True}

    repository = payload.get("repository") or {}
    if not isinstance(repository, dict):
        repository = {}

    logger.info(
        json.dumps(
            {
                "full_name": repository.get("full_name"),
                "github_run_id": run.get("id"),
                "head_sha": run.get("head_sha"),
                "head_branch": run.get("head_branch"),
                "html_url": run.get("html_url"),
                "workflow_path": run.get("path"),
                "conclusion": conclusion,
            }
        )
    )
    return {"accepted": True}
