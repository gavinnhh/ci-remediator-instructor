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

Tables are created on startup. There is no migration tool. A repeated `(full_name, github_run_id)` returns the existing row. If `sqs_message_id` is already set, the handler does not send again. A received event returns 200. If the database write fails, the handler prints a warning and does not send. If `SQS_QUEUE_URL` is unset, it prints a warning and the message body. If the URL is set and `SendMessage` fails, it prints a warning and leaves `sqs_message_id` empty.

`pytest` does not use your URLs. `tests/conftest.py` forces `sqlite:///:memory:` and a moto queue.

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

Set the SQS variables from "Local SQS" before this script when you want the row's `sqs_message_id` filled. Without `SQS_QUEUE_URL` the post still returns 200 and prints a warning.

The script posts `examples/workflow_run.completed.failure.json` twice. The first response is 200 and prints one SQS line after `SendMessage`. The second is 200 and does not insert a second row. Expect one `runs` row for `gavinnhh/agent-demo-inventory`, run `40025688343`, conclusion `failure`, status `queued`, `logs_url` set, `log_s3_key` null, and `sqs_message_id` filled. `attempts` exists and stays empty.

Read it yourself:

```bash
PGPASSWORD=ci psql -h 127.0.0.1 -p 5432 -U ci -d ci_remediator \
  -c "select full_name, github_run_id, clone_url, logs_url, conclusion, status, log_s3_key from runs;"
```

Tear the container down when finished. That deletes the rows.

```bash
docker rm -f ci-remediator-pg
```

## Local SQS

Use this when AWS SQS is not available. It is the same `SendMessage` path. `SQS_QUEUE_URL` is the queue, and `SQS_ENDPOINT_URL` points boto3 at the local process instead of AWS.

From the repo root, with the venv activated:

```bash
docker run -d --name ci-remediator-sqs -p 9324:9324 softwaremill/elasticmq-native

export AWS_REGION=us-east-1
export AWS_ACCESS_KEY_ID=test
export AWS_SECRET_ACCESS_KEY=test
export AWS_DEFAULT_REGION=us-east-1
export SQS_ENDPOINT_URL=http://127.0.0.1:9324
export SQS_QUEUE_URL=http://127.0.0.1:9324/000000000000/ci-remediator
export DATABASE_URL=sqlite:///./ci-remediator.db

python scripts/local_sqs_check.py
```

The script creates the queue, posts the saved failure twice, then receives. Expect `first 200`, `second 200`, and `message_count 1`. The body has `full_name`, `clone_url`, and `logs_url`. It does not have `status`.

A Postgres `DATABASE_URL` works here too. The sqlite file is enough to prove the send.

Tear the container down when finished. Delete `ci-remediator.db` if you used the sqlite URL.

```bash
docker rm -f ci-remediator-sqs
```

## Worker

The API image does not start the worker. From the repo root:

```bash
python -m worker.sqs_worker
```

The worker downloads `logs_url`, stores the zip in `AWS_S3_BUCKET`, then runs the LangGraph in `app/agent/`. Prepare clones `clone_url` at `head_sha` and unzips that zip. Remediate is one `claude -p`. Validate runs an allowlisted command from the workflow YAML. Three failed validates set `needs_manual`. A pass opens one draft pull request.

`pytest` mocks Claude, git, GitHub, and S3. It does not call them.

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

A push to this repo redeploys the API. `POST /webhook` returns 200 for a delivery it can accept. An accepted failure is parsed, written to Postgres, then sent with `SendMessage` when `SQS_QUEUE_URL` is set. The same JSON is printed so it shows in Deploy Logs. The message includes `full_name`, `clone_url`, and `logs_url`. Set `DATABASE_URL` to the RDS endpoint. Leave `SQS_QUEUE_URL` unset until the queue exists. A placeholder URL makes boto3 call AWS; a failed call prints a warning and the handler still returns 200. Leave `SQS_ENDPOINT_URL` unset on Railway.
