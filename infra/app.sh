#!/usr/bin/env bash
# Build the web app image in CodeBuild (no local Docker), push it to ECR and run it on ECS Express Mode,
# pointed at the agents on AgentCore Runtime (.run/agentcore.json, written by infra/agentcore.py deploy).
#   infra/app.sh deploy    build, push, create or update the service, print the URL
#   infra/app.sh url       print the URL
#   infra/app.sh destroy   delete the service (image, roles and build project stay)
# Re-running deploy updates the service in place.
set -euo pipefail
cd "$(dirname "$0")/.."
export AWS_PAGER=""
REGION=${AWS_REGION:-us-east-1}
ACCOUNT=$(aws sts get-caller-identity --query Account --output text)
BUCKET="strands-loop-agentcore-$ACCOUNT-$REGION"
REPO=strands-loop-app
PROJECT=strands-loop-app-build
BUILD_ROLE=strands-loop-codebuild
TASK_ROLE=strands-loop-app-task
SERVICE=strands-loop-app
REGISTRY="$ACCOUNT.dkr.ecr.$REGION.amazonaws.com"
SERVICE_ARN="arn:aws:ecs:$REGION:$ACCOUNT:service/default/$SERVICE"
STATE=.run/agentcore.json

arn_of() { python3 -c "import json,sys; print(json.load(open('$STATE'))[sys.argv[1]])" "$1"; }

url() {
  echo "$(aws ecs describe-express-gateway-service --region "$REGION" --service-arn "$SERVICE_ARN" \
    --query 'service.activeConfigurations[0].ingressPaths[0].endpoint' --output text)"
}

build() {  # tag -> image in ECR
  local tag=$1
  aws ecr describe-repositories --repository-names "$REPO" --region "$REGION" >/dev/null 2>&1 ||
    aws ecr create-repository --repository-name "$REPO" --region "$REGION" >/dev/null
  if ! aws iam get-role --role-name "$BUILD_ROLE" >/dev/null 2>&1; then
    aws iam create-role --role-name "$BUILD_ROLE" --assume-role-policy-document '{"Version":"2012-10-17",
      "Statement":[{"Effect":"Allow","Principal":{"Service":"codebuild.amazonaws.com"},"Action":"sts:AssumeRole"}]}' >/dev/null
    sleep 10
  fi
  aws iam put-role-policy --role-name "$BUILD_ROLE" --policy-name build --policy-document "{
    \"Version\":\"2012-10-17\",\"Statement\":[
      {\"Effect\":\"Allow\",\"Action\":[\"logs:CreateLogGroup\",\"logs:CreateLogStream\",\"logs:PutLogEvents\"],
       \"Resource\":\"arn:aws:logs:$REGION:$ACCOUNT:log-group:/aws/codebuild/$PROJECT*\"},
      {\"Effect\":\"Allow\",\"Action\":[\"s3:GetObject\",\"s3:GetObjectVersion\"],\"Resource\":\"arn:aws:s3:::$BUCKET/app/*\"},
      {\"Effect\":\"Allow\",\"Action\":\"ecr:GetAuthorizationToken\",\"Resource\":\"*\"},
      {\"Effect\":\"Allow\",\"Action\":[\"ecr:BatchCheckLayerAvailability\",\"ecr:CompleteLayerUpload\",\"ecr:InitiateLayerUpload\",
        \"ecr:PutImage\",\"ecr:UploadLayerPart\",\"ecr:BatchGetImage\",\"ecr:GetDownloadUrlForLayer\"],
       \"Resource\":\"arn:aws:ecr:$REGION:$ACCOUNT:repository/$REPO\"}]}"
  local src=.run/app-src.zip
  rm -f "$src"
  zip -qr "$src" Dockerfile agents app -x '*/__pycache__/*'
  (cd infra && zip -q "../$src" buildspec.yml)
  aws s3 cp --quiet "$src" "s3://$BUCKET/app/src.zip"
  local env="[{\"name\":\"REGISTRY\",\"value\":\"$REGISTRY\"},{\"name\":\"IMAGE_REPO_NAME\",\"value\":\"$REPO\"}]"
  if ! aws codebuild batch-get-projects --names "$PROJECT" --region "$REGION" --query 'projects[0].name' --output text | grep -q "$PROJECT"; then
    aws codebuild create-project --region "$REGION" --name "$PROJECT" \
      --source "type=S3,location=$BUCKET/app/src.zip" --artifacts type=NO_ARTIFACTS \
      --environment "{\"type\":\"LINUX_CONTAINER\",\"image\":\"aws/codebuild/standard:7.0\",\"computeType\":\"BUILD_GENERAL1_SMALL\",\"privilegedMode\":true,\"environmentVariables\":$env}" \
      --service-role "arn:aws:iam::$ACCOUNT:role/$BUILD_ROLE" >/dev/null
  fi
  local id
  id=$(aws codebuild start-build --region "$REGION" --project-name "$PROJECT" \
    --environment-variables-override "name=IMAGE_TAG,value=$tag" --query build.id --output text)
  echo "CodeBuild $id"
  while :; do
    st=$(aws codebuild batch-get-builds --region "$REGION" --ids "$id" --query 'builds[0].buildStatus' --output text)
    [ "$st" = IN_PROGRESS ] || break
    sleep 10
  done
  echo "build $st"
  [ "$st" = SUCCEEDED ]
}

deploy() {
  [ -f "$STATE" ] || { echo "no $STATE: run python3 infra/agentcore.py deploy first" >&2; exit 1; }
  local tag
  tag=$(git rev-parse --short HEAD)$(git diff --quiet HEAD -- agents app Dockerfile || echo "-$(date +%s)")
  build "$tag"
  local image="$REGISTRY/$REPO:$tag"
  local r j c
  r=$(arn_of researcher); j=$(arn_of judge); c=$(arn_of content_builder)

  if ! aws iam get-role --role-name "$TASK_ROLE" >/dev/null 2>&1; then
    aws iam create-role --role-name "$TASK_ROLE" --assume-role-policy-document '{"Version":"2012-10-17",
      "Statement":[{"Effect":"Allow","Principal":{"Service":"ecs-tasks.amazonaws.com"},"Action":"sts:AssumeRole"}]}' >/dev/null
  fi
  # The web app's only permission: call these three runtimes (and their DEFAULT endpoint).
  aws iam put-role-policy --role-name "$TASK_ROLE" --policy-name invoke-agents --policy-document "{
    \"Version\":\"2012-10-17\",\"Statement\":[{\"Effect\":\"Allow\",
      \"Action\":[\"bedrock-agentcore:InvokeAgentRuntime\",\"bedrock-agentcore:GetAgentCard\"],
      \"Resource\":[\"$r\",\"$r/*\",\"$j\",\"$j/*\",\"$c\",\"$c/*\"]}]}"

  local container="{\"image\":\"$image\",\"containerPort\":8080,\"environment\":[
    {\"name\":\"RESEARCHER_ARN\",\"value\":\"$r\"},{\"name\":\"JUDGE_ARN\",\"value\":\"$j\"},
    {\"name\":\"CONTENT_BUILDER_ARN\",\"value\":\"$c\"},{\"name\":\"AWS_REGION\",\"value\":\"$REGION\"}]}"
  local existing
  existing=$(aws ecs describe-express-gateway-service --region "$REGION" --service-arn "$SERVICE_ARN" \
    --query 'service.status.statusCode' --output text 2>/dev/null || true)
  if [ "$existing" = ACTIVE ]; then
    aws ecs update-express-gateway-service --region "$REGION" --service-arn "$SERVICE_ARN" \
      --primary-container "$container" >/dev/null
  else
    aws ecs create-express-gateway-service --region "$REGION" --service-name "$SERVICE" \
      --execution-role-arn "arn:aws:iam::$ACCOUNT:role/ecsTaskExecutionRole" \
      --infrastructure-role-arn "arn:aws:iam::$ACCOUNT:role/ecsInfrastructureRoleForExpressServices" \
      --task-role-arn "arn:aws:iam::$ACCOUNT:role/$TASK_ROLE" \
      --health-check-path /healthz --cpu 512 --memory 1024 \
      --scaling-target '{"minTaskCount":1,"maxTaskCount":1}' \
      --primary-container "$container" >/dev/null
  fi
  echo "image $image"
  url
}

destroy() {
  aws ecs delete-express-gateway-service --region "$REGION" --service-arn "$SERVICE_ARN" >/dev/null && echo "deleted $SERVICE"
}

"${1:-url}" "${@:2}"
