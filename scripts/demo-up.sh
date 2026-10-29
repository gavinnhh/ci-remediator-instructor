#!/usr/bin/env bash
# Bring the demo up: AWS with Terraform, then the cluster with kubectl.
#
#   scripts/demo-up.sh                      # deploys the code in this folder
#   IMAGE_TAG=abc1234 scripts/demo-up.sh    # deploys an older image instead, no build
#
# Steps:
#   0. Checks: tools installed, AWS_ACCESS_KEY_ID not set in this shell (a sourced .env would
#      make Terraform run as the wrong user), and the AWS CLI logged in. If it is not, prints
#      the one-time `aws configure` steps and stops. Reads only GITHUB_TOKEN and
#      ANTHROPIC_API_KEY from .env; every other line in .env is ignored. If either is
#      missing, prints where to create it and stops.
#      Base layer: terraform apply on terraform/base (SQS, S3, ECR, IAM, DB password, Railway
#      key), only when its plan has changes. On later runs it prints "No changes."
#      Image: the worker runs the code in this folder. The image is tagged with the git
#      commit. If ECR already has that tag, it is reused (no Docker needed). Otherwise it is
#      built and pushed, which needs Docker Desktop running. Uncommitted changes build every run.
#   1. terraform apply on terraform/demo: RDS, EKS Auto Mode, IAM roles for the worker and
#      KEDA. Shows the plan and waits for yes. About 15 minutes.
#   2. aws eks update-kubeconfig: kubectl context ci-tf.
#   3. KEDA: install the release manifest, give its ServiceAccount the KEDA role, restart it.
#   4. Worker Secret: DATABASE_URL, queue, bucket, region from Terraform; GITHUB_TOKEN and
#      ANTHROPIC_API_KEY from .env. No AWS keys.
#   5. Worker: ServiceAccount with the worker role, then the Deployment with the ECR image.
#   6. ScaledObject: scale the worker on SQS depth. Then print Pods, ScaledObject, and HPA,
#      and the five Railway variables, secrets included, ready to paste.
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

GITHUB_HELP="GITHUB_TOKEN: a fine-grained token at https://github.com/settings/personal-access-tokens/new
  Resource owner gavinnhh, Only select repositories: agent-demo-inventory.
  Permissions: Actions read, Contents read and write, Pull requests read and write.
  Fine-grained tokens expire; GitHub emails before they do. Regenerate keeps the settings."
ANTHROPIC_HELP="ANTHROPIC_API_KEY: https://console.anthropic.com/settings/keys, Create Key.
  Needs credit on the account (Settings, Billing)."
ENV_HELP="Put it in $ROOT/.env as NAME=value, one per line, no quotes. .env is gitignored.
Details: E2E-SETUP.md, Step 7."

env_value() { { grep -E "^$1=" "$ROOT/.env" 2>/dev/null || true; } | tail -1 | cut -d= -f2-; }
GITHUB_TOKEN_VALUE="$(env_value GITHUB_TOKEN)"
ANTHROPIC_API_KEY_VALUE="$(env_value ANTHROPIC_API_KEY)"
[ -n "$GITHUB_TOKEN_VALUE" ] || die "GITHUB_TOKEN is missing from .env.
$GITHUB_HELP
$ENV_HELP"
[ -n "$ANTHROPIC_API_KEY_VALUE" ] || die "ANTHROPIC_API_KEY is missing from .env.
$ANTHROPIC_HELP
$ENV_HELP"

step "AWS identity (Terraform and kubectl run as this)"
if ! aws sts get-caller-identity --query Arn --output text; then
  cat >&2 <<'EOF'

The AWS CLI is not logged in. Set it up once on this machine:
  1. AWS console, IAM, Users, gavin-eks (an admin user, never root), Security credentials,
     Create access key, "Command Line Interface (CLI)". The secret is shown only once.
  2. aws configure
       AWS Access Key ID:     the key ID from step 1
       AWS Secret Access Key: the secret from step 1
       Default region name:   us-west-1
       Default output format: json
  3. aws sts get-caller-identity     # should end in :user/gavin-eks
Then run this script again. Details: E2E-SETUP.md, "Before you start: log the AWS CLI in".
EOF
  exit 1
fi

# Base layer: applied only when its plan has changes, which is the first run, after
# demo-down.sh --all, or after an edit to terraform/base. demo-down.sh leaves it alone.
step "Base layer (SQS, S3, ECR, IAM, database password, Railway key)"
terraform -chdir="$BASE" init -input=false >/dev/null
rc=0
terraform -chdir="$BASE" plan -input=false -detailed-exitcode >/dev/null || rc=$?
case "$rc" in
  0) echo "No changes." ;;
  2) terraform -chdir="$BASE" apply ;;
  *) die "terraform plan failed in terraform/base" ;;
esac

REGION="$(terraform -chdir="$BASE" output -raw region)"
REPO_URL="$(terraform -chdir="$BASE" output -raw ecr_repository_url)"
REPO_NAME="${REPO_URL#*/}"

image_exists() {
  aws ecr describe-images --region "$REGION" --repository-name "$REPO_NAME" \
    --image-ids "imageTag=$1" >/dev/null 2>&1
}

# The worker always runs the code in this folder. Tags are immutable in ECR, so a tag is a
# commit: an image for the current commit is reused, otherwise it is built. Uncommitted changes
# get a unique suffix and are built every run.
build_and_push() {
  TAG="$(git -C "$ROOT" rev-parse --short HEAD)"
  if [ -n "$(git -C "$ROOT" status --porcelain --untracked-files=no)" ]; then
    TAG="$TAG-dirty-$(date +%Y%m%d%H%M%S)"
  fi
  if image_exists "$TAG"; then
    step "Image $TAG (the current commit) is already in ECR. Not rebuilding."
    return
  fi
  command -v docker >/dev/null || die "docker is not installed. The code changed since the last image, so it must be built."
  docker info >/dev/null 2>&1 || die "Docker is not running. Start Docker Desktop and run this again. The code changed since the last image, so it must be built."
  docker buildx version >/dev/null 2>&1 || die "docker buildx is not available"
  step "Build and push $REPO_URL:$TAG (linux/amd64, a few minutes)"
  aws ecr get-login-password --region "$REGION" \
    | docker login --username AWS --password-stdin "${REPO_URL%%/*}"
  docker buildx build --platform linux/amd64 -t "$REPO_URL:$TAG" --push "$ROOT"
}

# Before the 15-minute apply, so a broken build fails fast.
if [ -n "${IMAGE_TAG:-}" ]; then
  TAG="$IMAGE_TAG"
  image_exists "$TAG" || die "Image $REPO_URL:$TAG is not in ECR"
else
  build_and_push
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

Railway variables. Set once; they stay the same until demo-down.sh --all:
DATABASE_URL=$DATABASE_URL
AWS_REGION=$REGION
SQS_QUEUE_URL=$SQS_QUEUE_URL
AWS_ACCESS_KEY_ID=$(terraform -chdir="$BASE" output -raw api_access_key_id)
AWS_SECRET_ACCESS_KEY=$(terraform -chdir="$BASE" output -raw api_secret_access_key)
EOF
