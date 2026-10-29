# Terraform

Builds the AWS side so the demo can be torn down after class and brought back before the next one.
Terraform manages AWS only. Railway, GitHub, and what runs inside the cluster are not in it:
`scripts/demo-up.sh` deploys the cluster side with `kubectl`, the same commands as
`../E2E-SETUP.md`.

This is a separate stack from the one built by hand in the console (`ci-fix`, `ci-fix-sqs`,
`database-1`). Every name here starts with `ci-tf`, so the two never collide, and Terraform does
not touch the hand-built one.

**Status: written, not applied.** Nothing in this folder has been run yet.

## Two layers

| Layer | Folder | Creates | Lifetime | Cost while it exists |
| --- | --- | --- | --- | --- |
| Base | `base/` | SQS queue and DLQ, S3 log bucket, ECR repository, IAM policies, the Railway IAM user, the database password | Created once, kept | About $0. Cents for stored images. |
| Demo | `demo/` | RDS Postgres, EKS Auto Mode cluster, IAM roles for the worker and KEDA ServiceAccounts | `demo-up.sh` / `demo-down.sh` | Roughly $5 to $7 a day: EKS control plane, Auto Mode nodes, RDS |

Why two: everything Railway points at lives in the base layer or never changes. The queue URL and
the Railway access key are in the base. The database is recreated with the same identifier and the
same password, and RDS gives it the same endpoint, so `DATABASE_URL` is the same too. Railway is
set up once and never touched again.

On `demo-down.sh`, the run history in Postgres is lost. The archived logs in S3 stay.

```text
scripts/demo-up.sh
  0. terraform apply (base)            only when its plan has changes, e.g. the first run
     docker buildx --push              when the code has no image yet, tagged with the git commit
  1. terraform apply (demo)            RDS, EKS, IAM roles
  2. aws eks update-kubeconfig         kubectl context ci-tf
  3. kubectl apply KEDA 2.21.0         and give its ServiceAccount the KEDA role
  4. kubectl create secret             DATABASE_URL from Terraform, tokens from .env, no AWS keys
  5. kubectl apply k8s/                the worker, from the newest image in ECR
  6. kubectl apply ScaledObject        scale on queue depth

scripts/demo-down.sh
  1. kubectl delete                    worker and KEDA, so Auto Mode drains its nodes
  2. terraform destroy (demo)          the base layer stays
```

## Design choices

| Choice | Why |
| --- | --- |
| Default VPC, public subnets, no NAT gateway | Same as the hand-built stack. Nodes reach GitHub, Anthropic, SQS, and S3 directly. A NAT gateway costs about $1 a day and is not needed. |
| RDS public, port 5432 open | Railway runs outside AWS with no fixed IP. The 32-character password protects it. `db_allowed_cidrs` narrows it. |
| EKS Auto Mode, `general-purpose` pool | Same as the hand-built cluster. AWS adds a node when Pods are Pending. The image is amd64 only, and this pool runs amd64. |
| IRSA for the worker and KEDA | No AWS keys in the cluster. The Secret holds only `DATABASE_URL`, the queue and bucket names, `GITHUB_TOKEN`, and `ANTHROPIC_API_KEY`. |
| No final snapshot, no backups | Demo data. `destroy` leaves nothing behind and nothing to pay for. |
| Image build in `demo-up.sh`, not Terraform | A build is an action on new code, not infrastructure that should exist. Terraform stays AWS-only, and the script decides when to build. |
| No GitHub deploy role | `demo-up.sh` builds and pushes from the laptop. `.github/workflows/deploy-worker.yml` stays off. |

## Prerequisites

**Terraform 1.6 or newer:**

```bash
brew tap hashicorp/tap
brew install hashicorp/tap/terraform
terraform version
```

**The AWS CLI, logged in as your admin IAM user** (`gavin-eks`). Terraform and kubectl use the
same credentials. See "Before you start: log the AWS CLI in" in `../E2E-SETUP.md`.

```bash
unset AWS_ACCESS_KEY_ID AWS_SECRET_ACCESS_KEY AWS_SESSION_TOKEN   # in case .env was sourced
aws sts get-caller-identity --query Arn --output text             # .../user/gavin-eks
```

Both scripts refuse to run if `AWS_ACCESS_KEY_ID` is set in the shell.

**kubectl, Docker with buildx, and `.env`** at the repo root with `GITHUB_TOKEN` and
`ANTHROPIC_API_KEY`. The scripts read only those two from it. How to create them is step 7 in
`../E2E-SETUP.md`. The GitHub token needs Contents and Pull requests read/write, and Actions read,
on `agent-demo-inventory`.

## Bring the demo up

```bash
scripts/demo-up.sh
```

The same command every time. About 20 minutes, almost all of it EKS. Terraform shows each plan and
asks for `yes`.

**The first run** does three extra things before the cluster:

1. Creates the base layer. Every line in that plan should be `+ create`.
2. Builds the worker image from the repo root (linux/amd64) and pushes it to the new, empty
   `ci-tf-worker` repository, tagged with the current git commit, for example `7c4d81f`. A few
   minutes. Uncommitted changes get a `-dirty-<time>` suffix, since ECR tags are immutable.
3. Then the demo layer, as on every run.

**Later runs** print "No changes." for the base layer. After an edit under `terraform/base`, the
script shows that plan and asks for `yes` first.

**The worker always runs the code in this folder.** The image tag is the git commit:

| Your folder | What `demo-up.sh` does |
| --- | --- |
| Committed, and ECR has an image for this commit | Reuses it. No build, Docker not needed. |
| Committed, no image for this commit yet | Builds and pushes, a few minutes. Docker Desktop must be running. |
| Uncommitted changes | Builds a `<commit>-dirty-<time>` image, every run. |

`IMAGE_TAG=7c4d81f scripts/demo-up.sh` deploys an older image instead, without building. It stops
if that tag is not in ECR. ECR keeps the last 10 images.

At the end the script prints the Pods, the ScaledObject, the HPA, and the five Railway variables
with their real values, secrets included. Check:

```bash
kubectl --context ci-tf -n ci-remediator get pods          # 1 worker Running
kubectl --context ci-tf -n ci-remediator get hpa           # TARGETS 0/1 (avg)
kubectl --context ci-tf -n ci-remediator logs deploy/ci-remediator-worker -f   # worker ready
gh workflow run ci.yml -R gavinnhh/agent-demo-inventory --ref main
```

A PR on `ci-remediate/<run id>` appears on `agent-demo-inventory` within a few minutes.

Running it again on a stack that is already up is safe. It applies the same state and restarts the
worker. To deploy new worker code, commit it and run `scripts/demo-up.sh`.

### Point Railway at this stack (first run only)

Railway is not needed for the worker to start, so this comes after the first `demo-up.sh`. Until it
is done, Railway still points at the old values and no CI failure reaches the new queue.

Railway, the API service, Variables, Raw Editor: paste the five `NAME=value` lines from the end of
the `demo-up.sh` output.

| Variable | Source |
| --- | --- |
| `DATABASE_URL` | `terraform -chdir=terraform/demo output -raw database_url` |
| `AWS_REGION` | `us-west-1` |
| `SQS_QUEUE_URL` | `terraform -chdir=terraform/base output -raw sqs_queue_url` |
| `AWS_ACCESS_KEY_ID` | `terraform -chdir=terraform/base output -raw api_access_key_id` |
| `AWS_SECRET_ACCESS_KEY` | `terraform -chdir=terraform/base output -raw api_secret_access_key` |

The access key belongs to IAM user `ci-tf-api`, which may only call `SendMessage` on the queue.
Terraform creates it, so its secret is in `base/terraform.tfstate`, next to the database password.
Do not create another key for this user in the console.

Saving variables redeploys the service. No `GITHUB_TOKEN`, `ANTHROPIC_API_KEY`, or
`AWS_S3_BUCKET` on Railway.

These values stay the same on every later `demo-up.sh`, so this is done once.

## Take the demo down

```bash
scripts/demo-down.sh
```

About 10 to 15 minutes. Terraform shows what it will destroy and asks for `yes`. EKS, the nodes,
and RDS stop billing. While it is down, Railway still answers GitHub with 200, fails to store the
run, logs a warning, and queues nothing.

## Full teardown

```bash
scripts/demo-down.sh --all
```

Also destroys the base layer: the queue, the log bucket and its logs, the ECR images, and the IAM
users and the Railway access key. Coming back means the first run again: `demo-up.sh` rebuilds the
image, and Railway needs all five variables again, since the queue URL, key, and password are new.

## State

Each layer keeps local state: `base/terraform.tfstate` and `demo/terraform.tfstate`. Both are
gitignored. The base state holds the database password and the Railway access key, and the demo
layer reads the password from there.

Do not delete either file while its layer exists. Without it Terraform no longer knows what it
created, and `destroy` cannot clean up. For a team, move both to an S3 backend with locking.

## Variables

| Layer | Variable | Default | Notes |
| --- | --- | --- | --- |
| base | `name` | `ci-tf` | Prefix for every resource in both layers. The demo layer reads it from the base. |
| base | `region` | `us-west-1` | Same for both layers, read the same way. |
| base | `log_retention_days` | `90` | S3 deletes `runs/` after this many days. |
| demo | `kubernetes_version` | `1.36` | Same as `ci-fix`. |
| demo | `postgres_version` | `18` | Major version. RDS picks the latest minor. |
| demo | `db_instance_class` | `db.t4g.micro` | |
| demo | `db_allowed_cidrs` | `["0.0.0.0/0"]` | Who can reach port 5432. Railway needs it open. |

Override in `base/terraform.tfvars` or `demo/terraform.tfvars`, both gitignored.

## Common errors

| Error | Cause |
| --- | --- |
| `Unable to find remote state` or `Unsupported attribute` on `local.base` | The base layer is not applied. `demo-up.sh` applies it when its outputs are missing; check that step did not fail. |
| `Docker is not running` | The code changed since the last image, so it must be built. Start Docker Desktop and rerun. |
| `Image ...:<tag> is not in ECR` | `IMAGE_TAG` names a tag that was never pushed, or one ECR expired. Drop `IMAGE_TAG`. |
| `docker login` or push `denied` | The AWS CLI is not `gavin-eks`, or Docker's ECR login expired. Rerun; the script logs in each build. |
| `EntityAlreadyExists` on an IAM user or policy | `name` matches something that already exists. Keep `ci-tf` while the hand-built stack exists. |
| HPA `TARGETS <unknown>/1` | KEDA cannot read the queue. Check the `keda-operator` ServiceAccount has the `eks.amazonaws.com/role-arn` annotation and the operator was restarted after it: rerun `demo-up.sh`. |
| Worker log: `AccessDenied` on SQS or S3 | The worker Pod started before its ServiceAccount had the role annotation. `kubectl --context ci-tf -n ci-remediator rollout restart deployment/ci-remediator-worker`. |
| kubectl: `the server has asked for the client to provide credentials` | kubectl runs as a different identity from the one that ran `apply`, often because `.env` was sourced. `unset AWS_ACCESS_KEY_ID AWS_SECRET_ACCESS_KEY`. |
| `destroy` hangs on the cluster's security group or subnets | Something outside Terraform still uses them, such as a node Auto Mode has not drained. Wait a few minutes and run `demo-down.sh` again. |
