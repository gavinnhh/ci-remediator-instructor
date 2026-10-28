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

The worker downloads `logs_url`, stores the zip in `AWS_S3_BUCKET`, then runs the LangGraph in `app/agent/`. Prepare clones `clone_url` at `head_sha` and unzips that zip. Remediate is one `claude -p`. Validate runs an allowlisted command from the workflow YAML. Three failed validates set `needs_manual`. A pass opens one pull request, ready for review. The worker never merges.

`pytest` mocks Claude, git, GitHub, and S3. It does not call them.

A missing database or queue is a warning in the worker log. The worker sleeps 20 seconds and tries again. It does not exit.

## Kubernetes

The worker runs as a Deployment from `k8s/`. It is the same image as Railway, with the command overridden to `python -m worker.sqs_worker`. There is no Service and no port.

| File | Applied by |
| --- | --- |
| `k8s/namespace.yaml` | you and the deploy workflow |
| `k8s/worker-serviceaccount.yaml` | you and the deploy workflow |
| `k8s/worker-deployment.yaml` | you and the deploy workflow |
| `k8s/worker-scaledobject.yaml` | the deploy workflow, only when KEDA is installed |
| `k8s/worker-secret.example.yaml` | nobody. It shows the keys. |

### Local Kind

From the repo root:

```bash
kind create cluster --name ci-remediator
docker build -t ci-remediator:local .
kind load docker-image ci-remediator:local --name ci-remediator

kubectl apply -f k8s/namespace.yaml -f k8s/worker-serviceaccount.yaml
kubectl -n ci-remediator create secret generic ci-remediator-worker \
  --from-literal=DATABASE_URL=sqlite:////tmp/ci-remediator.db \
  --from-literal=SQS_QUEUE_URL=https://sqs.us-east-1.amazonaws.com/ACCOUNT_ID/ci-remediator \
  --from-literal=AWS_REGION=us-east-1 \
  --from-literal=AWS_S3_BUCKET=ci-remediator-logs \
  --from-literal=GITHUB_TOKEN=github_pat_placeholder \
  --from-literal=ANTHROPIC_API_KEY=sk-ant-placeholder
kubectl apply -f k8s/worker-deployment.yaml

kubectl -n ci-remediator rollout status deployment/ci-remediator-worker
kubectl -n ci-remediator get pods
kubectl -n ci-remediator logs deployment/ci-remediator-worker
```

With these placeholders the Pod is `Running` with 0 restarts. The log shows `worker ready`, then `WARNING: worker cannot poll yet: Unable to locate credentials`, every 20 seconds.

Tear it down. This also removes the `kind-ci-remediator` kubectl context. Switch back with `kubectl config use-context <name>`.

```bash
kind delete cluster --name ci-remediator
```

### EKS

`.github/workflows/deploy-worker.yml` runs on a push to `main`. Tests run first. A red test run does not deploy.

The deploy job is skipped until the repository variable `EKS_CLUSTER_NAME` is set. Set these repository variables (Settings, Secrets and variables, Actions, Variables):

- `AWS_ROLE_ARN`: the IAM role GitHub assumes through OIDC. It needs ECR push and `eks:DescribeCluster`, and an EKS access entry for kubectl.
- `AWS_REGION`
- `EKS_CLUSTER_NAME`
- `ECR_REPOSITORY`
- `WORKER_ROLE_ARN`: the IAM role on the worker ServiceAccount, for SQS and S3.
- `SQS_QUEUE_URL`: for the KEDA trigger.

No kubeconfig and no AWS keys are stored in GitHub. The job assumes `AWS_ROLE_ARN`, then `aws eks update-kubeconfig` writes a short-lived kubeconfig on the runner.

Autoscaling needs KEDA in the cluster. Without it the workflow prints a warning and the worker stays at 1 Pod. See "Autoscaling".

Create the Secret once on the cluster, with real values, before the first deploy. The workflow stops if it is missing. On EKS, leave out `AWS_ACCESS_KEY_ID` and `AWS_SECRET_ACCESS_KEY`. The ServiceAccount role supplies AWS credentials.

### Autoscaling

Each worker Pod takes one SQS message at a time (`MaxNumberOfMessages=1`), so the right number of Pods is about the number of jobs. The HPA resizes the Deployment. KEDA gives the HPA that number.

**Why not a plain CPU HPA.** A Pod waiting on Claude, a clone, or GitHub is nearly idle, and messages waiting in SQS use no cluster CPU. A CPU HPA stays at 1 Pod while the queue grows. A plain HPA only sees CPU and memory from metrics-server, plus whatever an adapter serves on the external metrics API (`external.metrics.k8s.io`). Something has to read SQS and serve it there.

**Who does what:**

| Piece | Job |
| --- | --- |
| KEDA operator | Calls SQS `GetQueueAttributes` and adds visible and in-flight messages. Creates and updates the HPA. Handles 0 to 1 Pods, which an HPA cannot. |
| KEDA metrics server | Serves that count on the external metrics API. When the HPA asks (about every 15s), it gets a fresh count from the operator. |
| HPA `keda-hpa-ci-remediator-worker` | Desired Pods = ceil(count / `queueLength`), between min 1 and max 10. Scales up at once, waits 5 minutes before scaling down. |
| Deployment | Creates or removes Pods. It has no `replicas` field, so a deploy does not reset the HPA's count. |
| EKS (Auto Mode, or a node group) | Adds a node when new Pods are Pending, removes it when idle. |
| Worker | Receives one message, repairs, deletes it. KEDA never receives or deletes. |

Do not add a second HPA for this Deployment. Two HPAs on one Deployment fight over the replica count.

**What KEDA is.** An application in the `keda` namespace: Deployments `keda-operator`, `keda-metrics-apiserver`, and `keda-admission`. Installing it adds the `ScaledObject`, `ScaledJob`, and `TriggerAuthentication` resource types, and registers the metrics server for external metrics. Until then `kubectl apply -f k8s/worker-scaledobject.yaml` fails, because the cluster does not know `ScaledObject`. That is why the workflow checks for the CRD first. `terraform/keda.tf` installs it with Helm. Without Helm:

```bash
kubectl apply --server-side -f https://github.com/kedacore/keda/releases/download/v2.21.0/keda-2.21.0.yaml
```

**Example: 5 CI failures at once.** 5 messages arrive. The one Pod takes 1, so 4 visible and 1 in flight. KEDA reads 5, the HPA sets 5 replicas, 4 new Pods go Pending, and EKS adds nodes. Each new Pod takes one message. While repairs run the count stays 5, because in-flight messages count. As each Pod deletes its message the count falls. About 5 minutes after it reaches 0, the HPA goes back to 1 Pod.

**Caveat.** The HPA does not know which Pod is busy, so scale-down can stop a Pod mid-repair. Its message is not deleted, so it reappears after the 85-minute visibility timeout and runs again. Nothing is lost, only delayed. KEDA's `ScaledJob` (one Kubernetes Job per message) avoids this.

**AWS access.** The `aws-sqs-queue` scaler is built into KEDA. Credentials are not. KEDA needs only `sqs:GetQueueAttributes` on the queue, supplied through the `TriggerAuthentication`:

| Method | How |
| --- | --- |
| `podIdentity: aws` (what `k8s/worker-scaledobject.yaml` uses) | The KEDA operator's ServiceAccount has an IAM role through IRSA. `terraform/iam.tf` creates it as `keda_irsa`. Needs the cluster's OIDC provider. |
| `secretTargetRef` | A Kubernetes Secret with `AWS_ACCESS_KEY_ID` and `AWS_SECRET_ACCESS_KEY`. Works without IRSA. |
| `awsRoleArn` | KEDA assumes a named role for this trigger. |

**Check that it works:**

```bash
kubectl get scaledobject -n ci-remediator   # READY True means KEDA can read the queue
kubectl get hpa -n ci-remediator            # TARGETS 0/1 (avg) is a real number; <unknown>/1 is not
kubectl logs -n keda deploy/keda-operator --tail=50 | grep -i -E "sqs|error|denied"
```

`READY False`, `<unknown>/1`, or `AccessDenied ... sqs:GetQueueAttributes` in the operator log all mean KEDA cannot read the queue. `NoCredentialProviders` means it has no credentials at all.

**Other ways to feed the HPA.** Prometheus with a CloudWatch exporter and Prometheus Adapter also serves SQS depth on the external metrics API, but that is three components and CloudWatch's SQS numbers lag 1 to 5 minutes. AWS's `k8s-cloudwatch-adapter` is deprecated in favor of KEDA.

## Terraform

`terraform/` creates the AWS side. It has not been applied. Every value the code reads from a placeholder is a Terraform output. Step-by-step instructions, including what to do after `apply` and how to tear down, are in `terraform/README.md`.

| File | Creates |
| --- | --- |
| `network.tf` | VPC, 2 private and 2 public subnets, one NAT gateway |
| `eks.tf` | EKS cluster, one managed node group, access entry for the GitHub deploy role |
| `rds.tf` | Postgres 16, private unless `db_allowed_cidrs` is set |
| `sqs.tf` | Job queue and dead-letter queue. Three receives without a delete moves a message to the DLQ. |
| `s3.tf` | Private log bucket. `runs/` expires after 90 days. |
| `ecr.tf` | Worker image repository |
| `iam.tf` | GitHub OIDC deploy role, worker role, KEDA role, and a SendMessage-only IAM user for Railway |
| `keda.tf` | KEDA, installed with Helm |

```bash
cd terraform
cp terraform.tfvars.example terraform.tfvars
terraform init
terraform plan
terraform apply
```

| Output | Goes to |
| --- | --- |
| `sqs_queue_url` | `SQS_QUEUE_URL` on Railway, in the worker Secret, and as a GitHub variable |
| `database_url` | `DATABASE_URL` on Railway and in the worker Secret. Read it with `terraform output -raw database_url`. |
| `s3_bucket` | `AWS_S3_BUCKET` in the worker Secret |
| `ecr_repository` | `ECR_REPOSITORY` GitHub variable |
| `eks_cluster_name` | `EKS_CLUSTER_NAME` GitHub variable. This turns on the deploy job. |
| `github_deploy_role_arn` | `AWS_ROLE_ARN` GitHub variable |
| `worker_role_arn` | `WORKER_ROLE_ARN` GitHub variable |
| `region` | `AWS_REGION` |
| `api_iam_user` | Create an access key for this user in the console, and put it on Railway |

Railway runs outside AWS. With `db_allowed_cidrs` empty, RDS is private and the Railway API cannot reach it. Opening it is a choice you make in `terraform.tfvars`.

State is local, in `terraform/terraform.tfstate`. It contains the database password. It is gitignored. Do not commit it.

EKS, the NAT gateway, and RDS bill by the hour. Tear everything down when you are done:

```bash
terraform destroy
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

A push to this repo redeploys the API. `POST /webhook` returns 200 for a delivery it can accept. An accepted failure is parsed, written to Postgres, then sent with `SendMessage` when `SQS_QUEUE_URL` is set. The same JSON is printed so it shows in Deploy Logs. The message includes `full_name`, `clone_url`, and `logs_url`. Set `DATABASE_URL` to the RDS endpoint. Leave `SQS_QUEUE_URL` unset until the queue exists. A placeholder URL makes boto3 call AWS; a failed call prints a warning and the handler still returns 200. Leave `SQS_ENDPOINT_URL` unset on Railway.
