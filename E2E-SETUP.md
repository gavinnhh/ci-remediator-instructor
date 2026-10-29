# End-to-end setup log

Goal: a CI run fails in `gavinnhh/agent-demo-inventory`, and a few minutes later a PR, ready for
review, appears on a `ci-remediate/<run id>` branch.

This is the path taken by hand in the AWS console, not through `terraform/`. Everything lives in
**us-west-1**, account `304247189135`. No secret is written here. Real values are in `.env`,
which is gitignored.

> **Don't want to create every AWS resource by hand?** Use [`terraform/README.md`](terraform/README.md)
> instead. Terraform creates the AWS side, and `scripts/demo-up.sh` / `scripts/demo-down.sh` bring
> the demo up and take it down. Three sections here still apply to that path: "Before you start:
> log the AWS CLI in", step 7 (the GitHub token and Anthropic key in `.env`), and the webhook on
> `agent-demo-inventory`, which is already set up.

## Checklist

| Step | What | Status |
|------|------|--------|
| 1 | Validate runs the workflow's setup steps | Done |
| 2 | RDS Postgres | Done |
| 3 | SQS queue | Done |
| 4 | S3 bucket for logs | Done |
| 5 | ECR repository | Done |
| 6 | EKS cluster (Auto Mode) | Done. IRSA deferred, see "Simple path" |
| 7 | GitHub token and Anthropic key | Done |
| 8 | Railway variables | Done |
| 9 | Worker on EKS | Done by hand from the laptop. deploy-worker workflow deferred |
| 10 | Trigger a failure and watch for the PR | Done, [PR #1](https://github.com/gavinnhh/agent-demo-inventory/pull/1) |
| 11 | KEDA autoscaling on SQS depth | Installed, Simple step 8 |
| 12 | Tear down | Not done, on purpose. See "Teardown and coming back" |

Deferred until after the first PR: IRSA instead of stored keys, the GitHub deploy role, and
marking a run `failed` once its retries are used up.

## Before you start: log the AWS CLI in

Every `aws` command in this doc, and every `kubectl --context ci-fix` command, runs as one IAM
identity on the laptop: the IAM user **`gavin-eks`**. That is separate from the console login
(root) and from the app's two IAM users, `ci-remediator-worker` and `ci-remediator-api`.

**The CLI is always exactly one identity.** It does not ask who you are. It uses the first
credentials it finds, in this order:

1. Environment variables `AWS_ACCESS_KEY_ID` and `AWS_SECRET_ACCESS_KEY` (and `AWS_SESSION_TOKEN`).
2. A named profile: `--profile <name>` on the command, or `export AWS_PROFILE=<name>`.
3. The `default` profile in `~/.aws/credentials`.

So choosing a user means choosing which credentials are in place. That one identity decides what
`aws` is allowed to do, and EKS checks the same identity against the cluster's access entries.

**Each person uses their own IAM user.** Someone following this doc in their own AWS account
creates their own admin IAM user and key, and replaces `gavin-eks` and the account ID
`304247189135` with theirs. Keys are never shared.

**How it is set up on this laptop.** AWS CLI v2 (`brew install awscli`) with the `default`
profile holding an access key for `gavin-eks` in `~/.aws/credentials`. No default region is set,
which is why every command passes `--region us-west-1`.

**Setting it up from scratch, or on another machine:**

1. Console, IAM, Users, `gavin-eks` (or a new admin user), Security credentials, Create access
   key, "Command Line Interface (CLI)". The setup steps create IAM users, EKS, RDS, and security
   group rules, so this user needs admin-level permissions. Do not use the root account's keys.
2. Store the key in the CLI. It asks for the key ID, the secret, a region, and an output format:

   ```bash
   aws configure            # region us-west-1 here means --region can be left off
   ```

   This writes `~/.aws/credentials` (the key) and `~/.aws/config` (the region). Neither is in the
   repo. To keep several identities, use `aws configure --profile <name>` and pick one with
   `--profile <name>` or `export AWS_PROFILE=<name>`.

3. Check who the CLI is:

   ```bash
   aws sts get-caller-identity --query Arn --output text
   # arn:aws:iam::304247189135:user/gavin-eks
   ```

**How kubectl authenticates.** `aws eks update-kubeconfig` does not store a password. It writes a
`ci-fix` context that runs `aws --region us-west-1 eks get-token --cluster-name ci-fix` on every
kubectl call, so kubectl is whoever the AWS CLI is. That identity also needs an EKS access entry
on the cluster (Step 6). Without one, kubectl gets "the server has asked for the client to provide
credentials" even though `aws sts get-caller-identity` works.

**The trap: `.env` overrides the profile.** `set -a && source .env` exports `AWS_ACCESS_KEY_ID`
and `AWS_SECRET_ACCESS_KEY`, and environment variables win over `~/.aws/credentials`. After that,
`aws` and `kubectl` run as `ci-remediator-worker`, which is denied almost everything. Before any
setup command:

```bash
unset AWS_ACCESS_KEY_ID AWS_SECRET_ACCESS_KEY AWS_SESSION_TOKEN
aws sts get-caller-identity --query Arn --output text   # must be user/gavin-eks
```

Or source `.env` only inside a subshell, `( set -a && source .env && set +a && ... )`, as the
database checks in this doc do.

**A safer alternative later.** IAM Identity Center (`aws configure sso`) gives short-lived
credentials from a browser login instead of a long-lived key in `~/.aws/credentials`.

## Step 1: Validate runs setup steps

**Problem.** agent-demo-inventory's `ci.yml` runs two steps:

```yaml
- run: make build   # creates .venv and installs pytest
- run: make test    # runs .venv/bin/python -m pytest
```

The validate node ran only the gate, `make test`. Without `make build` there is no `.venv`, so
the gate failed every attempt whether or not Claude's fix was right. Every run would end in
`needs_manual` and no PR would open. The image also had no `make`.

**Fix.**

- `app/agent/commands.py`: `plan_for` returns `(setup, gate)`. Setup is every allowlisted
  install step (`SETUP_PREFIXES`: `make build`, `pip install`, `npm ci`, ...) that appears in the
  YAML before the gate. Only the YAML supplies setup. Claude can still name a gate with
  `VALIDATE:`, never a setup step.
- `app/agent/nodes.py`: `_run_validation` runs the setup steps, then the gate, on every attempt.
  Claude may have changed the dependency list between attempts.
- `Dockerfile`: apt installs `make`.

**Verified.** In the built image against the failing commit `01d6c73`:

```
setup [['make', 'build']] gate ['make', 'test']
passed False
E       AttributeError: 'NoneType' object has no attribute 'api_key'
```

That is the real bug Claude is meant to fix, not a missing `.venv`.

## Step 2: RDS Postgres

**Created in the console.** RDS, Create database:

- Engine PostgreSQL (it came out as 18.3), instance `database-1`, master user `postgres`.
- Public access: Yes. The Railway API runs outside AWS and must write each webhook event before
  it is queued. Without that the worker never gets a job.
- No initial database name was set, so only the built-in `postgres` database existed.

**Endpoint.** `database-1.cn84ugco0lte.us-west-1.rds.amazonaws.com:5432`

**Connection hung at first.** Public access alone is not enough. RDS attached the VPC's default
security group `sg-891327fa`, which only lets in traffic from members of that same group.
Checked with:

```bash
aws rds describe-db-instances --region us-west-1 --db-instance-identifier database-1 \
  --query 'DBInstances[0].{public:PubliclyAccessible,sgs:VpcSecurityGroups[].VpcSecurityGroupId}'
aws ec2 describe-security-groups --region us-west-1 --group-ids sg-891327fa
```

**Opened port 5432.** Railway has no fixed egress IP on most plans, so the demo allows any source.
The 5432 port is still behind the master password.

```bash
aws ec2 authorize-security-group-ingress --region us-west-1 --group-id sg-891327fa \
  --ip-permissions 'IpProtocol=tcp,FromPort=5432,ToPort=5432,IpRanges=[{CidrIp=0.0.0.0/0,Description=ci-remediator demo}]'
```

`"Return": true` means the rule was added. Check it with:

```bash
nc -z -G 5 database-1.cn84ugco0lte.us-west-1.rds.amazonaws.com 5432
```

**Created the app database and tables.** The app runs `create_all` itself. It only needs the
database to exist.

```bash
set -a && source .env && set +a
.venv/bin/python - <<'PY'
import os, psycopg
base = os.environ["DATABASE_URL"].rsplit("/", 1)[0] + "/postgres"
with psycopg.connect(base, autocommit=True) as c:
    if not c.execute("select 1 from pg_database where datname='ci_remediator'").fetchone():
        c.execute("create database ci_remediator")
from app.db import init_db
init_db()
PY
```

Result: SSL in use, database `ci_remediator` created, tables `attempts` and `runs` present.

**`.env` line.** The same value goes on Railway and in the worker Secret.

```
DATABASE_URL=postgresql://postgres:<password>@database-1.cn84ugco0lte.us-west-1.rds.amazonaws.com:5432/ci_remediator
```

## Step 3: SQS

**Created in the console.** Standard queue `ci-fix-sqs`, console defaults, no dead-letter queue.

```
SQS_QUEUE_URL=https://sqs.us-west-1.amazonaws.com/304247189135/ci-fix-sqs
```

**Defaults are fine.** The queue says visibility timeout 30s and receive wait 0s, but
`worker/sqs_worker.py` passes `VisibilityTimeout=5100` and `WaitTimeSeconds=20` on every
`ReceiveMessage`, and per-receive values win. 5100 is `3 * (900 + 600) + 600`: three attempts of
Claude plus the gate, plus slack, so a second worker cannot start the same repair. Without a
dead-letter queue, a job that keeps failing is retried until the 4-day retention period ends.

**Checked the webhook against real RDS and SQS.** This posts the saved failure from `examples/`
twice:

```bash
set -a && source .env && set +a && unset SQS_ENDPOINT_URL
.venv/bin/python scripts/local_sqs_check.py
```

Result: both posts returned 200, one row in `runs` with status `queued` and an
`sqs_message_id`, and exactly one message on the queue. The second delivery was not sent again.

**Cleaned up afterwards.** The test row is a real failed run, so a worker would have picked it
up later. Deleted the rows from `attempts` and `runs` and deleted the message. Reading a message
hides it for the visibility timeout, so the delete had to wait the 30s for it to come back.
Queue ends at 0 visible, 0 in flight.

## Step 4: S3

**Created in the console.** Bucket `ci-remediator-logs` in us-west-1, defaults, public access
blocked. The app needs only the name, not a URL. The worker writes
`runs/{full_name}/{github_run_id}/logs.zip`.

```
AWS_S3_BUCKET=ci-remediator-logs
```

**Checked** region and write access, then removed the test object:

```bash
aws s3api get-bucket-location --bucket ci-remediator-logs   # "us-west-1"
aws s3 cp /tmp/s3check.txt s3://ci-remediator-logs/healthcheck.txt --region us-west-1
aws s3 rm s3://ci-remediator-logs/healthcheck.txt --region us-west-1
```

## Step 5: ECR

**Created in the console.** Private repository `ci-remediator-worker` in us-west-1, defaults
(tags mutable, which is fine because the workflow tags each image with the commit sha).

```
304247189135.dkr.ecr.us-west-1.amazonaws.com/ci-remediator-worker
```

The deploy workflow needs only the name, as the GitHub variable `ECR_REPOSITORY`. It gets the
registry part from `aws-actions/amazon-ecr-login`.

```bash
aws ecr describe-repositories --region us-west-1 --repository-names ci-remediator-worker
```

## Step 6: EKS

**Created in the console.** EKS, Create cluster, Quick configuration (with EKS Auto Mode):

- Name `ci-fix`, Kubernetes 1.36, us-west-1.
- Cluster IAM role and node IAM role from the "Create recommended role" buttons.
- Default VPC `vpc-5aa2553c`, the same one as RDS, so worker Pods reach Postgres inside the VPC.

**Why Auto Mode.** Fewer console steps, and AWS adds nodes when Pods do not fit. KEDA adds
worker Pods as the queue grows. With a fixed node group nothing would add machines, and extra
Pods would sit in Pending. Auto Mode costs a small fee on top of the instance price.

**Checked:**

```bash
aws eks describe-cluster --region us-west-1 --name ci-fix \
  --query 'cluster.{status:status,vpc:resourcesVpcConfig.vpcId,oidc:identity.oidc.issuer,auto:computeConfig.enabled,auth:accessConfig.authenticationMode}'
```

Status `ACTIVE`, Auto Mode on with node pools `general-purpose` and `system`, authentication
mode `API` (access entries), OIDC issuer present.

**kubectl was refused at first.** `update-kubeconfig` worked, but every call returned "the server
has asked for the client to provide credentials". The console was signed in as root, and the
creator gets the only admin access entry. The CLI runs as `gavin-eks`, which had none:

```bash
aws eks list-access-entries --region us-west-1 --cluster-name ci-fix
# AmazonEKSNodeRole, AWSServiceRoleForAmazonEKS, root. No gavin-eks.
```

Gave `gavin-eks` cluster admin with an access entry, the same mechanism the GitHub deploy role uses:

```bash
aws eks create-access-entry --region us-west-1 --cluster-name ci-fix \
  --principal-arn arn:aws:iam::304247189135:user/gavin-eks
aws eks associate-access-policy --region us-west-1 --cluster-name ci-fix \
  --principal-arn arn:aws:iam::304247189135:user/gavin-eks \
  --policy-arn arn:aws:eks::aws:cluster-access-policy/AmazonEKSClusterAdminPolicy \
  --access-scope type=cluster
aws eks update-kubeconfig --region us-west-1 --name ci-fix --alias ci-fix
kubectl --context ci-fix get nodes
```

One node is up for the `system` pool. Auto Mode adds a `general-purpose` node when the worker
Pod is scheduled.

## Step 7: GitHub token and Anthropic key

**GitHub token.** Fine-grained personal access token `ci-fix-demo`, created at
[github.com/settings/personal-access-tokens/new](https://github.com/settings/personal-access-tokens/new):

- Resource owner `gavinnhh`, only the repository `agent-demo-inventory`. The worker uses it to
  download logs, clone, push `ci-remediate/<run id>`, and open the draft PR, all on that repo.
  `ci-remediator-instructor` deploys through OIDC and never uses this token.
- Actions read, Contents read and write, Pull requests read and write. Metadata read is added
  automatically.
- Pasted into `.env` as `GITHUB_TOKEN`, never into chat or a committed file.

**Checked** with the GitHub API, printing only status codes:

| Call | Result |
|------|--------|
| `GET /repos/gavinnhh/agent-demo-inventory` | 200 |
| `GET .../actions/runs` | 8 runs |
| `GET .../actions/runs/40025688343/logs` | 302, the redirect to the zip download |
| `GET .../pulls` | 200 |
| `GET /repos/gavinnhh/ci-remediator-instructor/actions/runs` | 404, the token cannot see it |

The `permissions` field on the repo response shows the account's role (admin), not what the
token can do. Write access is first proven when the worker pushes.

**Anthropic key.** Created at console.anthropic.com, Settings, API Keys, and pasted into `.env`
as `ANTHROPIC_API_KEY`. Checked with the free model list call, status code only:

```bash
curl -s -o /dev/null -w "%{http_code}\n" https://api.anthropic.com/v1/models \
  -H "x-api-key: $ANTHROPIC_API_KEY" -H "anthropic-version: 2023-06-01"   # 200
```

200 proves the key is valid, not that the account has credit. An empty balance shows up as an
error from `claude -p` in the remediate step.

## Simple path: one Pod, one PR

The full setup adds IRSA (an OIDC provider and a worker role, so no keys are stored), KEDA
(scaling past one Pod), and a GitHub deploy role (deploys from Actions). None of it is needed for
the first PR. Without KEDA the Deployment runs one Pod. Railway is not needed either: the job is
sent from the laptop with `scripts/local_sqs_check.py`.

1. IAM user with an access key for the worker.
2. Build the image on the laptop and push it to ECR.
3. Namespace, Secret, ServiceAccount without the role annotation, and Deployment.
4. Send the saved failure to SQS from the laptop.
5. Watch the worker logs and the draft PR.

### Simple step 1: worker IAM user

**Created in the console.** IAM, Users, `ci-remediator-worker`, no console access. Inline policy
`worker`, the same permissions as `aws_iam_policy.worker` in `terraform/base/iam.tf`:

```json
{
  "Version": "2012-10-17",
  "Statement": [
    {
      "Effect": "Allow",
      "Action": ["sqs:ReceiveMessage", "sqs:DeleteMessage", "sqs:ChangeMessageVisibility", "sqs:GetQueueAttributes"],
      "Resource": "arn:aws:sqs:us-west-1:304247189135:ci-fix-sqs"
    },
    {
      "Effect": "Allow",
      "Action": ["s3:GetObject", "s3:PutObject"],
      "Resource": "arn:aws:s3:::ci-remediator-logs/runs/*"
    }
  ]
}
```

Access key, "Application running outside AWS", added to `.env` as `AWS_ACCESS_KEY_ID` and
`AWS_SECRET_ACCESS_KEY`.

**Checked** with the keys from `.env`:

| Call | Result |
|------|--------|
| `sts get-caller-identity` | `user/ci-remediator-worker` |
| `sqs get-queue-attributes` | allowed |
| `s3 cp` to `runs/` | allowed |
| `s3 rm` | denied, no delete permission |
| `sqs send-message` | denied, only the API sends |
| `s3 ls` (list buckets) | denied |

The test object was removed with the `gavin-eks` profile.

**Watch out.** `source .env` puts these keys in the shell, and they win over `~/.aws`. Run
`unset AWS_ACCESS_KEY_ID AWS_SECRET_ACCESS_KEY` before admin commands, or they run as the worker.

### Simple step 2: image to ECR

Built on the laptop. The Mac is arm64 and the `general-purpose` node pool only starts amd64
machines (`kubernetes.io/arch In ["amd64"]`), so the build targets `linux/amd64`. It includes
uncommitted work, since it builds from the working copy.

```bash
aws ecr get-login-password --region us-west-1 | docker login --username AWS --password-stdin 304247189135.dkr.ecr.us-west-1.amazonaws.com
docker buildx build --platform linux/amd64 -t 304247189135.dkr.ecr.us-west-1.amazonaws.com/ci-remediator-worker:v1 --push .
aws ecr describe-images --region us-west-1 --repository-name ci-remediator-worker   # tag v1, ~282 MB
```

### Simple step 3: worker on EKS

No node was created by hand. The Pod goes Pending, Auto Mode starts a machine for it, and the
Pod is scheduled there.

```bash
kubectl --context ci-fix apply -f k8s/namespace.yaml
kubectl --context ci-fix -n ci-remediator create secret generic ci-remediator-worker \
  --from-env-file=.env --dry-run=client -o yaml | kubectl --context ci-fix apply -f -
# No IRSA yet, so the ServiceAccount has no role annotation. The keys come from the Secret.
kubectl --context ci-fix -n ci-remediator create serviceaccount ci-remediator-worker \
  --dry-run=client -o yaml | kubectl --context ci-fix apply -f -
sed "s#image: ci-remediator:local#image: 304247189135.dkr.ecr.us-west-1.amazonaws.com/ci-remediator-worker:v1#; s#imagePullPolicy: IfNotPresent#imagePullPolicy: Always#" \
  k8s/worker-deployment.yaml | kubectl --context ci-fix apply -f -
```

Re-run the `create secret ... | apply` line after any change to `.env`, then
`kubectl --context ci-fix -n ci-remediator rollout restart deployment/ci-remediator-worker`.
The Pod reads env only at start.

**What happened, about 35 seconds end to end:**

1. `FailedScheduling`: the only node is in the `system` pool, which is tainted for AWS components.
2. `Nominated ... nodeclaim/general-purpose-scpzs`: Auto Mode decided to start a machine.
3. New node `c5a.large` (amd64) in `general-purpose`. Image pulled from ECR in 8 seconds. The
   Auto Mode node role can already pull from ECR.
4. Logs end with `worker ready`, then silence: it is long-polling an empty queue.

```bash
kubectl --context ci-fix get nodes -L karpenter.sh/nodepool,node.kubernetes.io/instance-type
kubectl --context ci-fix -n ci-remediator logs deploy/ci-remediator-worker -f
```

### Two key pairs, two files

| IAM user | Used by | Recorded in | Allowed |
|----------|---------|-------------|---------|
| `ci-remediator-worker` | Worker Pod on EKS | `.env`, then the Kubernetes Secret | SQS receive/delete/extend, S3 `runs/*` get/put |
| `ci-remediator-api` | Webhook API on Railway | `.env.railway`, pasted into Railway Variables | `sqs:SendMessage` only |

Both are entered as `AWS_ACCESS_KEY_ID` and `AWS_SECRET_ACCESS_KEY`, because boto3 reads exactly
those. The Railway pair is recorded at the bottom of `.env` as `RAILWAY_AWS_ACCESS_KEY_ID` and
`RAILWAY_AWS_SECRET_ACCESS_KEY`; no code reads those names. Drop the prefix when pasting into
Railway. Trade-off: the Secret is built from the whole file with `--from-env-file=.env`, so the
Railway pair also sits in the worker Pod, unused. `.env.railway` is the alternative that keeps it
out. `.gitignore` ignores `.env` and `.env.*` except `.env.example`.

**`ci-remediator-api` created in the console** with inline policy `send-message`:

```json
{
  "Version": "2012-10-17",
  "Statement": [
    { "Effect": "Allow", "Action": "sqs:SendMessage", "Resource": "arn:aws:sqs:us-west-1:304247189135:ci-fix-sqs" }
  ]
}
```

**Checked without sending a message,** since the running worker would pick up a test job.
IAM's policy simulator, run with the admin profile:

```bash
aws iam list-access-keys --user-name ci-remediator-api        # Active
aws iam simulate-principal-policy --policy-source-arn arn:aws:iam::304247189135:user/ci-remediator-api \
  --action-names sqs:SendMessage sqs:ReceiveMessage sqs:DeleteMessage \
  --resource-arns arn:aws:sqs:us-west-1:304247189135:ci-fix-sqs
# SendMessage allowed, ReceiveMessage implicitDeny, DeleteMessage implicitDeny
```

### Simple step 4: Railway variables

Railway runs only the webhook API: receive the event, save the run, send the job to SQS. Five
variables, in the service's Variables tab:

| Variable | Value |
|----------|-------|
| `DATABASE_URL` | same as `.env` |
| `AWS_REGION` | `us-west-1` |
| `SQS_QUEUE_URL` | `https://sqs.us-west-1.amazonaws.com/304247189135/ci-fix-sqs` |
| `AWS_ACCESS_KEY_ID` | the `RAILWAY_AWS_ACCESS_KEY_ID` value |
| `AWS_SECRET_ACCESS_KEY` | the `RAILWAY_AWS_SECRET_ACCESS_KEY` value |

Not on Railway: `AWS_S3_BUCKET`, `GITHUB_TOKEN`, `ANTHROPIC_API_KEY`. The API never reads them,
and a leak there could push code or spend Claude credit. Also no `SQS_ENDPOINT_URL`, which would
point boto3 at a local ElasticMQ that does not exist.

```bash
curl -s https://ci-remediator-instructor-production.up.railway.app/health   # {"status":"ok"}
```

### Simple step 5: GitHub webhook

Already configured on `agent-demo-inventory`. Checked with:

```bash
gh api repos/gavinnhh/agent-demo-inventory/hooks \
  --jq '.[] | {active, events, url: .config.url, content_type: .config.content_type}'
```

Active, events `push` and `workflow_run`, JSON, URL
`https://ci-remediator-instructor-production.up.railway.app/webhook`.

### Simple step 6: trigger a failure

`main` on `agent-demo-inventory` already has Bug A, so no breaking push is needed:

```bash
gh workflow run ci.yml -R gavinnhh/agent-demo-inventory --ref main
gh run list -R gavinnhh/agent-demo-inventory -L 1
gh api repos/gavinnhh/agent-demo-inventory/hooks/702279631/deliveries \
  --jq '.[0:4][] | "\(.delivered_at) \(.event) \(.action) \(.status_code)"'
kubectl --context ci-fix -n ci-remediator logs deploy/ci-remediator-worker -f
```

**First run, `40443868157`: everything up to the push worked.**

| Hop | Evidence |
|-----|----------|
| CI fails | conclusion `failure` |
| GitHub to Railway | `workflow_run completed` delivered, 200 |
| Railway to RDS and SQS | row `processing`, `sqs_message_id` set |
| Worker archives logs | `log_s3_key` set |
| Claude fixes, gate passes | `attempts`: n=1, passed true |
| Push | `WARNING: worker left the message on the queue: git push failed` |

**Cause: the token had Contents read-only.** Clone and log download only read, so they worked.
Found with a dry-run push from the laptop, which checks write access without creating a branch:

```bash
git push --dry-run "https://x-access-token:${GITHUB_TOKEN}@github.com/gavinnhh/agent-demo-inventory.git" \
  HEAD:refs/heads/ci-remediate/dryrun-check
# remote: Permission to gavinnhh/agent-demo-inventory.git denied to gavinnhh. ... 403
```

Fix: edit the fine-grained token `ci-fix-demo`, Contents read and write. The token value does
not change.

**Code change from this.** `git()` in `app/agent/git.py` used to drop stderr entirely, because it
can contain the tokenized remote. It now keeps stderr with the token replaced by `***`, so the
worker log shows GitHub's reason instead of just "git push failed". Test:
`test_git_error_keeps_the_reason_but_not_the_token`.

**The real cause was the token's repository access.** The token page showed "Public
repositories", which is read-only on every public repo and hides the repository permissions.
Fixed by choosing "Only select repositories", `agent-demo-inventory`, then under Repositories,
Add permissions: Contents read and write, Pull requests read and write, Actions read. The token
value did not change, so `.env` and the Secret stayed as they were. The dry-run push then printed
`* [new branch] HEAD -> ci-remediate/dryrun-check` (a dry run creates nothing).

**The stuck message.** The SQS console showed 0 available, 1 in flight. The worker holds a
message hidden for the 85-minute visibility timeout and did not delete it, so it comes back
about 85 minutes after the run and retries. Instead of waiting, the old run was marked handled.
When its message returns, `process_message` sees `needs_manual`, returns, and the worker deletes
it. Then a fresh run:

```bash
# in .venv python with DATABASE_URL from .env
update runs set status='needs_manual' where github_run_id=40443868157;
gh workflow run ci.yml -R gavinnhh/agent-demo-inventory --ref main
```

**Second run, `40444430201`: draft PR in about one minute.**

```
20:29:31  no row yet (CI still running)
20:29:46  queued
20:30:18  processing, logs archived
20:30:33  succeeded, https://github.com/gavinnhh/agent-demo-inventory/pull/1, 1 attempt
```

- [PR #1](https://github.com/gavinnhh/agent-demo-inventory/pull/1): draft, open, branch
  `ci-remediate/40444430201` into `main`, one file `src/inventory/service.py`.
- Claude's fix: `__init__` takes an optional `config` and defaults to `Config("demo-api-key")`
  instead of `None`, so `reserve()` no longer hits `None.api_key`.
- S3 has `runs/gavinnhh/agent-demo-inventory/<run id>/logs.zip` for both runs.
- The image is still `v1`, so the log line for the first failure is the old short
  "git push failed". The redacted-stderr fix ships with the next image.

### Simple step 7: image v2, PRs ready for review

`v1` opened PR #1 as a draft. The code now opens a normal PR (no `draft` field) and keeps git's
stderr with the token redacted. Committed as `0411b49`. Updating the worker by hand, since the
deploy-worker workflow is still off:

```bash
docker buildx build --platform linux/amd64 -t 304247189135.dkr.ecr.us-west-1.amazonaws.com/ci-remediator-worker:v2 --push .
kubectl --context ci-fix -n ci-remediator set image deployment/ci-remediator-worker \
  worker=304247189135.dkr.ecr.us-west-1.amazonaws.com/ci-remediator-worker:v2
kubectl --context ci-fix -n ci-remediator rollout status deployment/ci-remediator-worker
```

No Pod is deleted by hand. `set image` changes the Deployment, which starts a `v2` Pod and then
stops the `v1` one. Deleting the Pod alone would bring back `v1`, since the tag did not change.
Roll back with `set image ... :v1`.

**Third run, `40445192098`:** about 50 seconds from trigger to
[PR #2](https://github.com/gavinnhh/agent-demo-inventory/pull/2), `isDraft: false`, branch
`ci-remediate/40445192098`, one attempt.

### Simple step 8: KEDA autoscaling

**Status: installed.** KEDA 2.21.0 on `ci-fix`. The worker scales from 1 to 10 Pods on SQS depth.
How KEDA and the HPA work is in README section "Autoscaling".

**The plan for the hand-built cluster.** `k8s/worker-scaledobject.yaml` authenticates KEDA with
`podIdentity: aws`, which needs IRSA (the cluster's OIDC provider and a KEDA IAM role). The simple
path skipped IRSA. Instead, KEDA reads the worker's existing keys from the `ci-remediator-worker`
Secret. That IAM user already has `sqs:GetQueueAttributes`, the only permission KEDA needs.

1. Install KEDA. No Helm needed. Pick a release that supports the cluster's Kubernetes version
   (1.36 here). Wait for its three Pods:

   ```bash
   kubectl --context ci-fix apply --server-side \
     -f https://github.com/kedacore/keda/releases/download/v2.21.0/keda-2.21.0.yaml
   kubectl --context ci-fix -n keda wait --for=condition=Available deploy --all --timeout=240s
   kubectl --context ci-fix -n keda get pods   # keda-admission, keda-metrics-apiserver, keda-operator
   kubectl --context ci-fix get apiservice v1beta1.external.metrics.k8s.io   # AVAILABLE True
   ```

   `keda-operator` may show 1 restart. It starts before its certificate is ready.

2. A `TriggerAuthentication` that reads keys from the Secret, instead of the repo's
   `podIdentity` version:

   ```bash
   cat <<'EOF' | kubectl --context ci-fix apply -f -
   apiVersion: keda.sh/v1alpha1
   kind: TriggerAuthentication
   metadata:
     name: ci-remediator-sqs
     namespace: ci-remediator
   spec:
     secretTargetRef:
       - parameter: awsAccessKeyID
         name: ci-remediator-worker
         key: AWS_ACCESS_KEY_ID
       - parameter: awsSecretAccessKey
         name: ci-remediator-worker
         key: AWS_SECRET_ACCESS_KEY
   EOF
   ```

3. The `ScaledObject` from `k8s/worker-scaledobject.yaml`, with the queue and region filled in.
   Only the `ScaledObject` document, since step 2 replaced the file's `TriggerAuthentication`:

   ```bash
   cat <<'EOF' | kubectl --context ci-fix apply -f -
   apiVersion: keda.sh/v1alpha1
   kind: ScaledObject
   metadata:
     name: ci-remediator-worker
     namespace: ci-remediator
   spec:
     scaleTargetRef:
       name: ci-remediator-worker
     minReplicaCount: 1
     maxReplicaCount: 10
     advanced:
       horizontalPodAutoscalerConfig:
         behavior:
           scaleDown:
             stabilizationWindowSeconds: 300
     triggers:
       - type: aws-sqs-queue
         authenticationRef:
           name: ci-remediator-sqs
         metadata:
           queueURL: https://sqs.us-west-1.amazonaws.com/304247189135/ci-fix-sqs
           awsRegion: us-west-1
           queueLength: "1"
   EOF
   ```

   No `pollingInterval` or `cooldownPeriod`. With `minReplicaCount: 1`, KEDA 2.21 warns that they
   do not affect scaling. The HPA reads the metric itself, and `stabilizationWindowSeconds`
   decides how long it waits before removing Pods.

4. Check it, as in README "Autoscaling":

   ```bash
   kubectl --context ci-fix -n ci-remediator get scaledobject   # READY True
   kubectl --context ci-fix -n ci-remediator get hpa            # keda-hpa-ci-remediator-worker, TARGETS 0/1 (avg)
   kubectl --context ci-fix -n keda logs deploy/keda-operator --tail=50 | grep -i -E "sqs|error|denied"
   ```

   `TARGETS 0/1` means KEDA read the queue. `<unknown>/1` means it could not: check the
   Secret's keys and the operator log.

5. Load test. Trigger 3 CI runs back to back on `agent-demo-inventory` (Actions, ci, Run
   workflow, three times) and watch:

   ```bash
   kubectl --context ci-fix -n ci-remediator get hpa -w    # TARGETS climbs to 3/1, REPLICAS to 3
   kubectl --context ci-fix -n ci-remediator get pods -w   # 2 new worker Pods start
   kubectl --context ci-fix get nodes -L karpenter.sh/nodepool -w   # Auto Mode adds nodes if needed
   ```

   Expected: 3 PRs, then back to 1 Pod about 5 minutes after the queue reaches 0. Close the PRs
   without merging afterwards.

   **Result.** Runs 40630927379, 40630929906, and 40630932838, started with
   `gh workflow run ci.yml -R gavinnhh/agent-demo-inventory --ref main` three times. The HPA read
   `3/1` and scaled to 3 Pods. Auto Mode added a `general-purpose` node for the Pending one. Each
   Pod took one run and opened PRs #9, #10, and #11 in about a minute. The queue reached 0, and
   5 minutes later the HPA went back to 1 Pod. It removed the oldest Pod and kept a new one: the
   HPA does not choose which Pod to stop.

**Undo**, without touching the worker:

```bash
kubectl --context ci-fix -n ci-remediator delete scaledobject ci-remediator-worker   # also deletes the HPA
kubectl --context ci-fix -n ci-remediator delete triggerauthentication ci-remediator-sqs
kubectl --context ci-fix delete -f https://github.com/kedacore/keda/releases/download/v2.21.0/keda-2.21.0.yaml
```

Deleting the ScaledObject leaves the Deployment at whatever replica count the HPA last set. Run
`kubectl --context ci-fix -n ci-remediator scale deployment/ci-remediator-worker --replicas=1`
afterwards.

**Later, the full version.** With IRSA (OIDC provider plus the KEDA role from
`terraform/demo/iam.tf`) the repo's `podIdentity` `TriggerAuthentication` works as written, and no
keys are in the cluster. `scripts/demo-up.sh` sets it up that way.

## Teardown and coming back

**Status: everything is still running on purpose.** Nothing below has been run. Do it when you
decide to. All commands run as `gavin-eks`; see "Before you start: log the AWS CLI in".

### What costs money

Rough us-west-1 on-demand prices. Check Billing, Cost Explorer for real numbers.

| Resource | While running | Notes |
|----------|---------------|-------|
| EKS control plane `ci-fix` | ~$0.10/hour, ~$2.40/day | Billed as long as the cluster exists. Cannot be paused. |
| EKS nodes (Auto Mode) | ~$3–4/day | `system` c6g.large and `general-purpose` c5a.large, plus the Auto Mode fee. |
| RDS `database-1` | ~$0.50/day | db.t4g.micro, plus 20 GB gp2 storage (~$2.60/month, billed even when stopped). |
| Public IPv4 addresses | ~$0.12/day each | RDS and each node in the default VPC's public subnets. |
| SQS `ci-fix-sqs` | ~$0 | Pay per request; idle long-polling is within the free tier. |
| S3 `ci-remediator-logs` | ~$0 | A few KB of zips. |
| ECR `ci-remediator-worker` | ~$0.10/month per GB | Three ~280 MB tags (v1, v2, v3). |
| IAM users, access keys, tokens | free | |

All in, roughly **$7–8 a day while everything runs**, nearly all of it EKS. Deleting the cluster
removes most of the bill. The rest can stay.

### Option A: delete EKS, keep the rest (recommended between demos)

Brings the bill to about RDS plus cents. Coming back takes about 20 minutes.

```bash
# 1. Remove the worker first so Auto Mode drains and terminates its node.
kubectl --context ci-fix delete namespace ci-remediator

# 2. Delete the cluster. Auto Mode nodes go with it. Takes ~10 minutes.
aws eks delete-cluster --region us-west-1 --name ci-fix
aws eks describe-cluster --region us-west-1 --name ci-fix --query cluster.status   # until ResourceNotFound
```

Kept as they are: RDS (data), SQS, S3, ECR images, both IAM users and keys, the GitHub token, the
Anthropic key, Railway, the webhook, `.env`.

While the worker is gone, Railway keeps accepting webhooks and queueing jobs. SQS holds them for 4
days, then drops them. Before bringing the worker back, purge the queue if those old runs should
not turn into PRs:

```bash
aws sqs purge-queue --region us-west-1 --queue-url https://sqs.us-west-1.amazonaws.com/304247189135/ci-fix-sqs
```

**Coming back from A:**

1. EKS console, us-west-1, Create cluster, Quick configuration (with EKS Auto Mode). Name
   `ci-fix`, cluster role `AmazonEKSClusterRole`, node role `AmazonEKSNodeRole` (both still exist,
   pick them from the list), default VPC `vpc-5aa2553c`.
2. If created while signed in as root, give `gavin-eks` access again (see Step 6):

   ```bash
   aws eks create-access-entry --region us-west-1 --cluster-name ci-fix \
     --principal-arn arn:aws:iam::304247189135:user/gavin-eks
   aws eks associate-access-policy --region us-west-1 --cluster-name ci-fix \
     --principal-arn arn:aws:iam::304247189135:user/gavin-eks \
     --policy-arn arn:aws:eks::aws:cluster-access-policy/AmazonEKSClusterAdminPolicy \
     --access-scope type=cluster
   ```

3. Reconnect kubectl. The new cluster has a new endpoint, so this rewrites the `ci-fix` context.

   ```bash
   aws eks update-kubeconfig --region us-west-1 --name ci-fix --alias ci-fix
   ```

4. Deploy the worker, same as Simple step 3, with the newest image tag in ECR:

   ```bash
   kubectl --context ci-fix apply -f k8s/namespace.yaml
   kubectl --context ci-fix -n ci-remediator create secret generic ci-remediator-worker \
     --from-env-file=.env --dry-run=client -o yaml | kubectl --context ci-fix apply -f -
   kubectl --context ci-fix -n ci-remediator create serviceaccount ci-remediator-worker \
     --dry-run=client -o yaml | kubectl --context ci-fix apply -f -
   sed "s#image: ci-remediator:local#image: 304247189135.dkr.ecr.us-west-1.amazonaws.com/ci-remediator-worker:v3#; s#imagePullPolicy: IfNotPresent#imagePullPolicy: Always#" \
     k8s/worker-deployment.yaml | kubectl --context ci-fix apply -f -
   kubectl --context ci-fix -n ci-remediator logs deploy/ci-remediator-worker -f   # worker ready
   ```

5. Trigger a run (Actions, ci, Run workflow on `agent-demo-inventory`) and wait for the PR.

### Option B: also stop RDS for a few days

Stops the instance charge. Storage is still billed. **AWS starts a stopped RDS instance again
automatically after 7 days**, so this is only for short breaks.

```bash
aws rds stop-db-instance --region us-west-1 --db-instance-identifier database-1
# Coming back:
aws rds start-db-instance --region us-west-1 --db-instance-identifier database-1
aws rds wait db-instance-available --region us-west-1 --db-instance-identifier database-1
```

While stopped, the Railway webhook still returns 200 to GitHub but prints a warning and queues
nothing, since it saves the run before sending to SQS.

### Option C: snapshot RDS and delete it, for longer breaks

A snapshot keeps the data for cents a month. Restoring with the same identifier, `database-1`, in
the same account and region gives the same endpoint hostname, and the snapshot keeps the same
password. So `DATABASE_URL` in `.env`, the Secret, and Railway does not change.

```bash
aws rds delete-db-instance --region us-west-1 --db-instance-identifier database-1 \
  --final-db-snapshot-identifier database-1-final
aws rds describe-db-snapshots --region us-west-1 --db-snapshot-identifier database-1-final \
  --query 'DBSnapshots[0].Status'   # available
```

**Coming back from C:**

```bash
aws rds restore-db-instance-from-db-snapshot --region us-west-1 \
  --db-instance-identifier database-1 \
  --db-snapshot-identifier database-1-final \
  --db-instance-class db.t4g.micro \
  --db-subnet-group-name default-vpc-5aa2553c \
  --vpc-security-group-ids sg-891327fa \
  --publicly-accessible
aws rds wait db-instance-available --region us-west-1 --db-instance-identifier database-1
nc -z -G 5 database-1.cn84ugco0lte.us-west-1.rds.amazonaws.com 5432
```

Leave the inbound rule `sgr-05c30077e316e298a` on `sg-891327fa` in place, or Railway cannot
reach the restored instance. Delete the snapshot once it is no longer needed:
`aws rds delete-db-snapshot --region us-west-1 --db-snapshot-identifier database-1-final`.

### Option D: remove everything for good

Only when the project is over. In this order, so nothing is left half-connected:

1. Option A (namespace, then cluster `ci-fix`). The `gavin-eks` access entry goes with it.
2. RDS `database-1`: delete, without a final snapshot if the data is not needed.
3. Inbound rule `sgr-05c30077e316e298a` on `sg-891327fa`. Remove it even after RDS is gone; the
   default security group is shared by everything in the VPC.

   ```bash
   aws ec2 revoke-security-group-ingress --region us-west-1 --group-id sg-891327fa \
     --security-group-rule-ids sgr-05c30077e316e298a
   ```

4. SQS `ci-fix-sqs`: delete the queue.
5. S3 `ci-remediator-logs`: empty it, then delete it. A bucket with objects cannot be deleted.
6. ECR `ci-remediator-worker`: delete with its images (`--force`).
7. IAM users `ci-remediator-worker` and `ci-remediator-api`: delete each access key, the inline
   policy, then the user.
8. IAM roles `AmazonEKSClusterRole` and `AmazonEKSNodeRole`, if nothing else uses them.
9. Railway: remove `DATABASE_URL`, `SQS_QUEUE_URL`, `AWS_REGION`, and the two AWS keys.
10. GitHub: revoke the token `ci-fix-demo`. Delete the webhook on `agent-demo-inventory` if the
    Railway API is going away too.
11. Anthropic: delete the API key.
12. Locally: `kubectl config delete-context ci-fix`, and delete `.env` and `.env.railway`.

Already done: PRs #1 to #3 closed, branches deleted. PR #4 (`ci-remediate/40445824627`) is still
open; close it without merging if `main` should keep Bug A for the next demo.
