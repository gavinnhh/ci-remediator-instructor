# Terraform

Creates the whole AWS side in one `apply` and removes it in one `destroy`. It has been validated
(`terraform validate`) but never applied.

This is a separate stack from the one built by hand in the console (`ci-fix`, `ci-fix-sqs`,
`database-1`; see `../E2E-SETUP.md`). Terraform does not know about those and will not touch them.

## What it creates

| File | Creates |
| --- | --- |
| `network.tf` | VPC, 2 private and 2 public subnets, one NAT gateway |
| `eks.tf` | EKS cluster with one managed node group (t3.large, 1 to 3 nodes), IRSA, admin access for whoever runs `apply`, and an access entry for the GitHub deploy role |
| `rds.tf` | Postgres 16, db.t4g.micro, database `ci_remediator`, user `ci`, random password. Private unless `db_allowed_cidrs` is set. |
| `sqs.tf` | Job queue and a dead-letter queue. Three receives without a delete moves a message to the DLQ. |
| `s3.tf` | Private, encrypted log bucket `<name>-logs-<account id>`. `runs/` expires after 90 days. |
| `ecr.tf` | Worker image repository |
| `iam.tf` | GitHub OIDC provider and deploy role, worker role (IRSA), KEDA role (IRSA), and a SendMessage-only IAM user for Railway |
| `keda.tf` | KEDA, installed with Helm into the new cluster |

Not created, on purpose: any secret. The worker Secret, the Railway access key, the GitHub token,
and the Anthropic key stay out of Terraform so they are never written to the state file.

## Cost

Roughly $8 to $10 a day while it exists: the EKS control plane (~$2.40/day), one t3.large node,
the NAT gateway (~$1/day plus data), and RDS. Run `terraform destroy` when done.

## 1. Prerequisites

**Terraform 1.6 or newer:**

```bash
brew tap hashicorp/tap
brew install hashicorp/tap/terraform
terraform version
```

The `hashicorp/terraform` Docker image works for `fmt`, `validate`, and `plan`, but not for
`apply`. Installing KEDA calls `aws eks get-token`, and that image has no AWS CLI.

**The AWS CLI, logged in as an admin IAM user.** Terraform uses the same credentials as `aws`.
See "Before you start: log the AWS CLI in" in `../E2E-SETUP.md`.

```bash
unset AWS_ACCESS_KEY_ID AWS_SECRET_ACCESS_KEY AWS_SESSION_TOKEN   # in case .env was sourced
aws sts get-caller-identity --query Arn --output text             # must be your admin user
```

Whoever runs `apply` becomes admin on the new cluster (`enable_cluster_creator_admin_permissions`),
so kubectl works afterwards without a manual access entry.

**`kubectl` and `gh`** (GitHub CLI, logged in with `gh auth login`) for the steps after `apply`.

## 2. Configure

```bash
cd terraform
cp terraform.tfvars.example terraform.tfvars
```

Edit `terraform.tfvars`. It is gitignored.

```hcl
name              = "ci-tf"
region            = "us-west-1"
github_repository = "gavinnhh/ci-remediator-instructor"

# Railway runs outside AWS. Empty keeps RDS private, and the Railway API cannot reach it.
db_allowed_cidrs = ["0.0.0.0/0"]
```

| Variable | Default | Notes |
| --- | --- | --- |
| `name` | `ci-remediator` | Prefix for every resource. **Change it while the hand-built stack exists.** With the default, `aws_iam_user.api` is `ci-remediator-api`, which was already created by hand, and `apply` fails. `ci-tf` keeps every name separate. |
| `region` | `us-east-1` | `us-west-1` matches the hand-built stack. |
| `github_repository` | `gavinnhh/ci-remediator-instructor` | The only repo allowed to assume the deploy role, and only from pushes to `main`. Never `agent-demo-inventory`. |
| `db_allowed_cidrs` | `[]` | `["0.0.0.0/0"]` moves RDS to public subnets and opens 5432. The 32-character password still protects it. Needed for Railway. |
| `kubernetes_version` | `1.33` | |
| `node_instance_type` | `t3.large` | |
| `node_max_size` | `3` | Caps nodes. KEDA can ask for 10 worker Pods; only what fits runs. |
| `db_instance_class` | `db.t4g.micro` | |
| `log_retention_days` | `90` | S3 lifecycle on `runs/`. |

## 3. Plan and apply

```bash
terraform init      # downloads the aws, helm, and random providers and the EKS, VPC, IAM modules
terraform fmt -check
terraform validate
terraform plan -out tfplan
```

Read the plan. On a first apply every line is `+ create`; the VPC, EKS, and IAM modules add many
resources beyond the ones written in these files. Anything showing
`- destroy` or `~ update` on a first run means the state or the names are not what you expect.

```bash
terraform apply tfplan
```

Takes 15 to 25 minutes. EKS is most of it, RDS about 5 minutes in parallel. If it fails partway,
fix the cause and run `terraform apply` again; it continues from what exists.

## 4. Outputs

```bash
terraform output
terraform output -raw database_url   # sensitive, so hidden from the plain list
```

| Output | Goes to |
| --- | --- |
| `region` | `AWS_REGION` everywhere |
| `sqs_queue_url` | `SQS_QUEUE_URL` on Railway, in the worker Secret, and as a GitHub variable |
| `database_url` | `DATABASE_URL` on Railway and in the worker Secret |
| `s3_bucket` | `AWS_S3_BUCKET` in the worker Secret |
| `ecr_repository` | `ECR_REPOSITORY` GitHub variable |
| `eks_cluster_name` | `EKS_CLUSTER_NAME` GitHub variable. Setting it turns on the deploy job. |
| `github_deploy_role_arn` | `AWS_ROLE_ARN` GitHub variable |
| `worker_role_arn` | `WORKER_ROLE_ARN` GitHub variable. Goes on the worker ServiceAccount. |
| `api_iam_user` | Create its access key in the console and put it on Railway |
| `sqs_dlq_url` | Not used by the code. Check it when jobs go missing. |

## 5. After apply: connect the app

Run these from `terraform/`.

**Connect kubectl:**

```bash
aws eks update-kubeconfig --region "$(terraform output -raw region)" \
  --name "$(terraform output -raw eks_cluster_name)" --alias ci-tf
kubectl --context ci-tf get nodes
kubectl --context ci-tf -n keda get pods     # KEDA was installed by apply
```

**Create the worker Secret.** No AWS keys: the worker gets SQS and S3 access through its
ServiceAccount role. Only the values Terraform cannot know:

```bash
kubectl --context ci-tf apply -f ../k8s/namespace.yaml
kubectl --context ci-tf -n ci-remediator create secret generic ci-remediator-worker \
  --from-literal=DATABASE_URL="$(terraform output -raw database_url)" \
  --from-literal=SQS_QUEUE_URL="$(terraform output -raw sqs_queue_url)" \
  --from-literal=AWS_REGION="$(terraform output -raw region)" \
  --from-literal=AWS_S3_BUCKET="$(terraform output -raw s3_bucket)" \
  --from-literal=GITHUB_TOKEN='github_pat_...' \
  --from-literal=ANTHROPIC_API_KEY='sk-ant-...'
```

Replace the last two with the real values. They end up in your shell history; `history -d` or a
fresh terminal afterwards if that matters.

**Set the GitHub repository variables** that turn on `.github/workflows/deploy-worker.yml`:

```bash
R=gavinnhh/ci-remediator-instructor
gh variable set AWS_REGION       -R $R -b "$(terraform output -raw region)"
gh variable set AWS_ROLE_ARN     -R $R -b "$(terraform output -raw github_deploy_role_arn)"
gh variable set ECR_REPOSITORY   -R $R -b "$(terraform output -raw ecr_repository)"
gh variable set WORKER_ROLE_ARN  -R $R -b "$(terraform output -raw worker_role_arn)"
gh variable set SQS_QUEUE_URL    -R $R -b "$(terraform output -raw sqs_queue_url)"
gh variable set EKS_CLUSTER_NAME -R $R -b "$(terraform output -raw eks_cluster_name)"   # last: this turns the deploy on
gh variable list -R $R
```

**Deploy the worker:**

```bash
gh workflow run deploy-worker.yml -R gavinnhh/ci-remediator-instructor --ref main
gh run watch -R gavinnhh/ci-remediator-instructor
kubectl --context ci-tf -n ci-remediator get pods
kubectl --context ci-tf -n ci-remediator logs deploy/ci-remediator-worker -f   # worker ready
```

The workflow builds the image, pushes it to ECR tagged with the commit sha, applies the
ServiceAccount with `WORKER_ROLE_ARN`, the Deployment, and the ScaledObject (KEDA is present), and
waits for the rollout. From now on every push to `main` deploys.

**Railway:**

1. IAM console, Users, the user from `terraform output -raw api_iam_user`, Security credentials,
   Create access key, "Application running outside AWS". Not created by Terraform, so the secret
   is not in state.
2. Railway, the API service, Variables: `DATABASE_URL`, `SQS_QUEUE_URL`, `AWS_REGION` from the
   outputs, and that user's `AWS_ACCESS_KEY_ID` and `AWS_SECRET_ACCESS_KEY`. No `GITHUB_TOKEN`,
   `ANTHROPIC_API_KEY`, or `AWS_S3_BUCKET` on Railway.

**Check end to end:**

```bash
kubectl --context ci-tf -n ci-remediator get scaledobject   # READY True
kubectl --context ci-tf -n ci-remediator get hpa            # TARGETS 0/1 (avg)
gh workflow run ci.yml -R gavinnhh/agent-demo-inventory --ref main
```

A PR on `ci-remediate/<run id>` should appear on `agent-demo-inventory` within a few minutes.

## 6. Tear down

Remove what Terraform does not own first, or `destroy` can hang on them:

```bash
gh variable delete EKS_CLUSTER_NAME -R gavinnhh/ci-remediator-instructor   # stops deploys to a cluster that is going away
kubectl --context ci-tf delete namespace ci-remediator                     # worker, Secret, ScaledObject
```

Delete the Railway user's access key in the IAM console (`destroy` cannot delete a user that still
has a key Terraform did not create). Empty the log bucket, which `destroy` refuses to delete while
it holds objects. ECR has `force_delete = true`, so its images go with it.

```bash
aws s3 rm "s3://$(terraform output -raw s3_bucket)" --recursive
```

Then:

```bash
terraform destroy
```

About 15 minutes. RDS has `skip_final_snapshot = true`, so the data is gone. Coming back is
`terraform apply` and section 5 again; the database starts empty and the app creates its tables.

Remove the other GitHub variables if the stack is not coming back:
`gh variable delete AWS_ROLE_ARN -R gavinnhh/ci-remediator-instructor`, and the same for the rest.

## State

State is local, `terraform/terraform.tfstate`. It contains the database password. It is
gitignored, along with `terraform.tfvars` and `.terraform/`. Do not commit it, and do not delete
it while the stack exists: without it Terraform no longer knows what it created, and `destroy`
cannot clean up. For a team, move it to an S3 backend with locking.

## Common errors

| Error | Cause |
| --- | --- |
| `EntityAlreadyExists: User with name ci-remediator-api already exists` | `name` is still the default while the hand-built user exists. Set `name = "ci-tf"`. |
| `EntityAlreadyExists` on the OIDC provider `token.actions.githubusercontent.com` | The account already has one (one per account). Import it: `terraform import aws_iam_openid_connect_provider.github arn:aws:iam::<account>:oidc-provider/token.actions.githubusercontent.com` |
| `BucketAlreadyExists` | Bucket names are global. The account id suffix normally prevents this; change `name`. |
| `helm_release.keda`: `Kubernetes cluster unreachable` or `exec: executable aws not found` | `apply` ran without the AWS CLI on PATH, for example in the Terraform Docker image. Run it natively. |
| kubectl: `the server has asked for the client to provide credentials` | kubectl is a different identity from the one that ran `apply`, often because `.env` was sourced. `unset AWS_ACCESS_KEY_ID AWS_SECRET_ACCESS_KEY`. |
| `destroy`: `DeleteConflict: Cannot delete entity, must delete access keys first` | The Railway user still has its console-created access key. Delete it in IAM, then `destroy` again. |
| `destroy`: `BucketNotEmpty` | Empty the bucket (section 6). |
