# ci-remediator

Public API for the CI remediator. This service acknowledges GitHub and does not repair builds.

## Local

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
export DATABASE_URL=sqlite:///./ci-remediator.db
uvicorn app.main:app --host 0.0.0.0 --port 8000
curl http://127.0.0.1:8000/health
```

`DATABASE_URL` is required before an accepted failure can be stored. On Railway, set it to the RDS URL:

```text
postgresql://USER:PASSWORD@your-instance.region.rds.amazonaws.com:5432/ci_remediator
```

Tables are created on startup. There is no migration tool. A repeated `(full_name, github_run_id)` returns the existing row and does not print another queue message. If the database write fails, the handler returns 500 and does not print the message.

`pytest` does not use this URL. `tests/conftest.py` forces `sqlite:///:memory:`.

## Local Postgres

Use this when RDS is not available. It is the same code path: `DATABASE_URL` points at Postgres, and `create_all` builds `runs` and `attempts`.

From the repo root, with the venv activated:

```bash
docker run -d --name ci-remediator-pg \
  -e POSTGRES_USER=ci \
  -e POSTGRES_PASSWORD=ci \
  -e POSTGRES_DB=ci_remediator \
  -p 5432:5432 \
  postgres:16

docker exec ci-remediator-pg pg_isready -U ci -d ci_remediator

export DATABASE_URL=postgresql://ci:ci@127.0.0.1:5432/ci_remediator
python scripts/local_postgres_check.py
```

The script posts `examples/workflow_run.completed.failure.json` twice. The first response is 200 and prints one SQS line. The second is 200 and does not insert a second row. Expect one `runs` row for `gavinnhh/agent-demo-inventory`, run `40025688343`, conclusion `failure`, status `queued`, `logs_url` set, and `log_s3_key` null. `attempts` exists and stays empty.

Read it yourself:

```bash
PGPASSWORD=ci psql -h 127.0.0.1 -p 5432 -U ci -d ci_remediator \
  -c "select full_name, github_run_id, clone_url, logs_url, conclusion, status, log_s3_key from runs;"
```

Tear the container down when finished. That deletes the rows.

```bash
docker rm -f ci-remediator-pg
```

## Docker

```bash
docker build -t ci-remediator .
docker run --rm -e PORT=8000 -e DATABASE_URL=sqlite:///./ci-remediator.db -p 8000:8000 ci-remediator
curl http://127.0.0.1:8000/health
```

## Railway

Create a service from this repository. Railway builds the root Dockerfile. Leave the start command empty. Enable public networking and set the healthcheck path to `/health`.

On `agent-demo-inventory`, add a webhook:

- Content type: `application/json`
- Event: `workflow_run`
- URL: `https://<railway-domain>/webhook`

A push to this repo redeploys the API. `POST /webhook` returns 200 for a delivery it can accept. An accepted failure is parsed, written to Postgres, then printed as the SQS message. That message includes `full_name`, `clone_url`, and `logs_url`. SQS is not connected yet. Set `DATABASE_URL` on the service to the RDS endpoint.
