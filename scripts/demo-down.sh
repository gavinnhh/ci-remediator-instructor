#!/usr/bin/env bash
# Take the demo down: EKS and RDS stop billing. The base layer (SQS, S3, ECR, IAM) stays, so
# demo-up.sh brings back the same queue, images, and DATABASE_URL, and Railway needs no change.
#
#   scripts/demo-down.sh          # demo layer only
#   scripts/demo-down.sh --all    # also the base layer: queue, bucket, images, IAM users
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
BASE="$ROOT/terraform/base"
DEMO="$ROOT/terraform/demo"
CONTEXT=ci-tf
KEDA_VERSION=2.21.0

step() { printf '\n==> %s\n' "$*"; }
die() { printf 'ERROR: %s\n' "$*" >&2; exit 1; }
k() { kubectl --context "$CONTEXT" --request-timeout=30s "$@"; }

ALL=false
case "${1:-}" in
  "") ;;
  --all) ALL=true ;;
  *) die "unknown argument: $1 (use --all or nothing)" ;;
esac

for tool in terraform aws kubectl; do
  command -v "$tool" >/dev/null || die "$tool is not installed"
done

if [ -n "${AWS_ACCESS_KEY_ID:-}" ]; then
  die "AWS_ACCESS_KEY_ID is set in this shell. Run: unset AWS_ACCESS_KEY_ID AWS_SECRET_ACCESS_KEY AWS_SESSION_TOKEN"
fi

step "AWS identity"
aws sts get-caller-identity --query Arn --output text \
  || die "The AWS CLI is not logged in. Run 'aws configure' with a gavin-eks access key, region us-west-1. Steps: scripts/demo-up.sh prints them, or E2E-SETUP.md, 'Before you start: log the AWS CLI in'."

# 1. Optional cleanup inside the cluster. Removing the workloads first lets Auto Mode drain its
# nodes. If the cluster is already unreachable, skip it: destroy still removes everything.
if [ -s "$DEMO/terraform.tfstate" ] && kubectl config get-contexts "$CONTEXT" >/dev/null 2>&1; then
  step "Remove the worker and KEDA"
  k -n ci-remediator delete scaledobject ci-remediator-worker --ignore-not-found || true
  k delete namespace ci-remediator --ignore-not-found --wait=true --timeout=180s || true
  k delete -f "https://github.com/kedacore/keda/releases/download/v$KEDA_VERSION/keda-$KEDA_VERSION.yaml" \
    --ignore-not-found >/dev/null || true
fi

# 2. AWS. terraform shows the plan and asks for yes.
if [ -s "$DEMO/terraform.tfstate" ]; then
  step "terraform destroy: EKS, RDS, IAM roles (about 10 to 15 minutes). The base layer stays."
  terraform -chdir="$DEMO" init -input=false >/dev/null
  terraform -chdir="$DEMO" destroy
  kubectl config delete-context "$CONTEXT" >/dev/null 2>&1 || true
else
  step "Demo layer has no state. Nothing to destroy."
fi

if [ "$ALL" = true ]; then
  cat <<'EOF'

==> Full teardown: the base layer too.
This deletes the SQS queue, the S3 log bucket with its logs, the ECR images, the IAM users,
the Railway access key, and the database password. Coming back: demo-up.sh rebuilds the image,
then paste all five Railway variables it prints, since the queue, key, and password are new.
EOF
  terraform -chdir="$BASE" init -input=false >/dev/null
  terraform -chdir="$BASE" destroy
fi

step "Down. Check the console for anything left: EKS, RDS, EC2 in $(terraform -chdir="$BASE" output -raw region 2>/dev/null || echo us-west-1)."
