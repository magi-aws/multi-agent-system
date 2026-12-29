#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
registry="${AWS_ACCOUNT_ID:?}.dkr.ecr.${AWS_REGION:?}.amazonaws.com"
[[ $AWS_ACCOUNT_ID =~ ^[0-9]{12}$ && $AWS_REGION =~ ^[a-z0-9-]+$ ]]
[[ $GITHUB_SHA =~ ^[a-f0-9]{40}$ && $GITHUB_RUN_ID =~ ^[0-9]+$ && $GITHUB_RUN_ATTEMPT =~ ^[0-9]+$ ]]
tag="$GITHUB_SHA-$GITHUB_RUN_ID-$GITHUB_RUN_ATTEMPT"
export DOCKER_BUILDKIT=1
export DOCKER_CONFIG
DOCKER_CONFIG=$(mktemp -d)
trap 'rm -rf -- "$DOCKER_CONFIG"' EXIT
ENGINE_REPO="$registry/magi/engine"
[[ $RDS_CA_SHA256 =~ ^[a-f0-9]{64}$ ]]
ca="$DOCKER_CONFIG/rds.pem"
curl --fail --silent --show-error --proto '=https' --retry 2 -o "$ca" https://truststore.pki.rds.amazonaws.com/global/global-bundle.pem
echo "$RDS_CA_SHA256  $ca" | sha256sum --check -
docker build -t "$ENGINE_REPO:$tag" --target staging --secret "id=rds_ca,src=$ca" --build-arg "RDS_CA_SHA256=$RDS_CA_SHA256" .
docker run --rm --network none "$ENGINE_REPO:$tag" python -c 'import iac_agent.__main__, boto3, psycopg, ssl; ssl.create_default_context(cafile="/etc/ssl/certs/magi-rds.pem")'
aws ecr get-login-password | docker login --username AWS --password-stdin "$registry"

publish_image() {
  local repo=$1 digest
  docker push "$repo:$tag" >&2 || return 1
  digest=$(aws ecr describe-images --repository-name "${repo#*/}" --image-ids "imageTag=$tag" \
    --query 'imageDetails[0].imageDigest' --output text) || return 1
  [[ $digest =~ ^sha256:[a-f0-9]{64}$ ]] || return 1
  printf '%s@%s' "$repo" "$digest"
}
image=$(publish_image "$ENGINE_REPO")
echo "$image" | tee -a "$GITHUB_STEP_SUMMARY"
echo "tag=$tag" >> "$GITHUB_OUTPUT"
echo "Release tag: $tag" >> "$GITHUB_STEP_SUMMARY"
