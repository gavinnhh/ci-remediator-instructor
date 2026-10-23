# ci-remediator

Public API for the CI remediator. This service acknowledges GitHub and does not repair builds.

## Local

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
uvicorn app.main:app --host 0.0.0.0 --port 8000
curl http://127.0.0.1:8000/health
```

## Docker

```bash
docker build -t ci-remediator .
docker run --rm -e PORT=8000 -p 8000:8000 ci-remediator
curl http://127.0.0.1:8000/health
```

## Railway

Create a service from this repository. Railway builds the root Dockerfile. Leave the start command empty. Enable public networking and set the healthcheck path to `/health`.

On `agent-demo-inventory`, add a webhook:

- Content type: `application/json`
- Event: `workflow_run`
- URL: `https://<railway-domain>/webhook`

A push to this repo redeploys the API. `POST /webhook` returns 200 for every delivery. An accepted failure is parsed, passed through a database placeholder, then printed as the SQS message. That message includes `clone_url` and `logs_url`. Real Postgres and SQS are not connected yet.
