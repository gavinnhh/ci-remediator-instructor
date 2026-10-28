#!/usr/bin/env bash
# Bring the demo up: AWS with Terraform, then the cluster with kubectl.
#
#   scripts/demo-up.sh             # deploys the newest image in ECR
#   IMAGE_TAG=v3 scripts/demo-up.sh
#
# Needs terraform, aws (logged in as your admin user), kubectl, and .env with GITHUB_TOKEN and
# ANTHROPIC_API_KEY. Safe to run again: every step applies, nothing is created twice.
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
BASE="$ROOT/terraform/base"
DEMO="$ROOT/terraform/demo"
CONTEXT=ci-tf
NAMESPACE=ci-remediator
KEDA_VERSION=2.21.0

step() { printf '\n==> %s\n' "$*"; }
die() { printf 'ERROR: %s\n' "$*" >&2; exit 1; }
k() { kubectl --context "$CONTEXT" "$@"; }

for tool in terraform aws kubectl; do
  command -v "$tool" >/dev/null || die "$tool is not installed. See terraform/README.md, Prerequisites."
done

# A sourced .env puts the worker's keys in this shell, and Terraform would run as that user.
if [ -n "${AWS_ACCESS_KEY_ID:-}" ]; then
  die "AWS_ACCESS_KEY_ID is set in this shell. Run: unset AWS_ACCESS_KEY_ID AWS_SECRET_ACCESS_KEY AWS_SESSION_TOKEN"
fi

env_value() { grep -E "^$1=" "$ROOT/.env" | tail -1 | cut -d= -f2-; }
[ -f "$ROOT/.env" ] || die ".env not found at $ROOT/.env"
GITHUB_TOKEN_VALUE="$(env_value GITHUB_TOKEN)"
ANTHROPIC_API_KEY_VALUE="$(env_value ANTHROPIC_API_KEY)"
[ -n "$GITHUB_TOKEN_VALUE" ] || die "GITHUB_TOKEN is empty in .env"
[ -n "$ANTHROPIC_API_KEY_VALUE" ] || die "ANTHROPIC_API_KEY is empty in .env"

step "AWS identity (Terraform and kubectl run as this)"
aws sts get-caller-identity --query Arn --output text

# 1. Base layer, first time only (or after demo-down.sh --all). demo-down.sh leaves it alone.
terraform -chdir="$BASE" init -input=false >/dev/null
if ! terraform -chdir="$BASE" output -raw ecr_repository_url >/dev/null 2>&1; then
  step "First run: base layer (SQS, S3, ECR, IAM, database password)"
  terraform -chdir="$BASE" apply
  die "Base layer created. Push the worker image and set up Railway (terraform/README.md, first-time setup), then run this again."
fi

# Fail before the 15-minute apply if there is nothing to deploy.
REGION="$(terraform -chdir="$BASE" output -raw region)"
REPO_URL="$(terraform -chdir="$BASE" output -raw ecr_repository_url)"
REPO_NAME="${REPO_URL#*/}"
TAG="${IMAGE_TAG:-$(aws ecr describe-images --region "$REGION" --repository-name "$REPO_NAME" \
  --query 'sort_by(imageDetails,&imagePushedAt)[-1].imageTags[0]' --output text)}"
if [ -z "$TAG" ] || [ "$TAG" = "None" ]; then
  die "No image in $REPO_URL. Push one first: terraform/README.md, 'Push the worker image'."
fi
step "Worker image: $REPO_URL:$TAG"

# 1. Demo layer: RDS, EKS, the ServiceAccount roles.
step "terraform apply: RDS, EKS Auto Mode, IAM roles (about 15 minutes)"
terraform -chdir="$DEMO" init -input=false
terraform -chdir="$DEMO" apply

CLUSTER="$(terraform -chdir="$DEMO" output -raw cluster_name)"
WORKER_ROLE_ARN="$(terraform -chdir="$DEMO" output -raw worker_role_arn)"
KEDA_ROLE_ARN="$(terraform -chdir="$DEMO" output -raw keda_role_arn)"
SQS_QUEUE_URL="$(terraform -chdir="$DEMO" output -raw sqs_queue_url)"
S3_BUCKET="$(terraform -chdir="$DEMO" output -raw s3_bucket)"
DATABASE_URL="$(terraform -chdir="$DEMO" output -raw database_url)"

# 2. kubectl.
step "kubectl context $CONTEXT"
aws eks update-kubeconfig --region "$REGION" --name "$CLUSTER" --alias "$CONTEXT" >/dev/null
k get nodes || true # Auto Mode starts with no nodes; the first Pod brings one up

# 3. KEDA, same manifest as E2E-SETUP.md step 8. It reads the queue as the KEDA role (IRSA):
# annotate its ServiceAccount, then restart so the new Pod gets the role.
step "KEDA $KEDA_VERSION"
k apply --server-side -f "https://github.com/kedacore/keda/releases/download/v$KEDA_VERSION/keda-$KEDA_VERSION.yaml" >/dev/null
k -n keda annotate serviceaccount keda-operator "eks.amazonaws.com/role-arn=$KEDA_ROLE_ARN" --overwrite
k -n keda rollout restart deployment/keda-operator
k -n keda wait --for=condition=Available deployment --all --timeout=600s
k wait --for=condition=Established crd/scaledobjects.keda.sh --timeout=60s

# 4. The worker Secret. Only what has no other source: no AWS keys, the role on the
# ServiceAccount gives SQS and S3 access. DATABASE_URL comes from Terraform, not .env.
step "Worker Secret"
k apply -f "$ROOT/k8s/namespace.yaml"
SECRET_ENV="$(mktemp)"
trap 'rm -f "$SECRET_ENV"' EXIT
chmod 600 "$SECRET_ENV"
{
  printf 'DATABASE_URL=%s\n' "$DATABASE_URL"
  printf 'AWS_REGION=%s\n' "$REGION"
  printf 'SQS_QUEUE_URL=%s\n' "$SQS_QUEUE_URL"
  printf 'AWS_S3_BUCKET=%s\n' "$S3_BUCKET"
  printf 'GITHUB_TOKEN=%s\n' "$GITHUB_TOKEN_VALUE"
  printf 'ANTHROPIC_API_KEY=%s\n' "$ANTHROPIC_API_KEY_VALUE"
} >"$SECRET_ENV"
k -n "$NAMESPACE" create secret generic ci-remediator-worker --from-env-file="$SECRET_ENV" \
  --dry-run=client -o yaml | k apply -f -

# 5. The worker, from the image already in ECR.
step "Worker Deployment"
sed "s#WORKER_ROLE_ARN_PLACEHOLDER#$WORKER_ROLE_ARN#" "$ROOT/k8s/worker-serviceaccount.yaml" | k apply -f -
sed "s#image: ci-remediator:local#image: $REPO_URL:$TAG#" "$ROOT/k8s/worker-deployment.yaml" | k apply -f -
# A rerun with only a Secret change would not restart the Pods.
k -n "$NAMESPACE" rollout restart deployment/ci-remediator-worker
k -n "$NAMESPACE" rollout status deployment/ci-remediator-worker --timeout=600s

# 6. Autoscaling on queue depth.
step "ScaledObject"
sed -e "s#SQS_QUEUE_URL_PLACEHOLDER#$SQS_QUEUE_URL#" -e "s#AWS_REGION_PLACEHOLDER#$REGION#" \
  "$ROOT/k8s/worker-scaledobject.yaml" | k apply -f -

step "Status"
sleep 20
k -n "$NAMESPACE" get pods,scaledobject,hpa

cat <<EOF

Up. Trigger a failure:
  gh workflow run ci.yml -R gavinnhh/agent-demo-inventory --ref main
  kubectl --context $CONTEXT -n $NAMESPACE logs deploy/ci-remediator-worker -f

HPA TARGETS should read 0/1. <unknown>/1 means KEDA cannot read the queue:
  kubectl --context $CONTEXT -n keda logs deploy/keda-operator --tail=50

First time only: Railway needs the values in terraform/README.md, 'Point Railway at this stack'.
They do not change on later runs.
EOF
