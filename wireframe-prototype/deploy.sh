#!/usr/bin/env bash
# Deploy the Sentinel Vision wireframe prototype to AWS (Mumbai):
# a DynamoDB table for the dummy backend's state, a Lambda function running the
# Flask app, and a public Lambda function URL. Safe to run again: it updates in place.
set -euo pipefail
cd "$(dirname "$0")"

REGION="${REGION:-ap-south-1}"
NAME="${NAME:-sentinel-vision-proto}"
TABLE="$NAME"
ROLE="$NAME-lambda"
PUBLIC_URL="${PUBLIC_URL:-https://sentinel.sarbananda.tech}"
export AWS_REGION="$REGION" AWS_PAGER=""

ACCOUNT=$(aws sts get-caller-identity --query Account --output text)

echo "== DynamoDB table $TABLE"
if ! aws dynamodb describe-table --table-name "$TABLE" >/dev/null 2>&1; then
  aws dynamodb create-table --table-name "$TABLE" --billing-mode PAY_PER_REQUEST \
    --attribute-definitions AttributeName=id,AttributeType=S --key-schema AttributeName=id,KeyType=HASH \
    --tags Key=project,Value=sentinel-vision-prototype >/dev/null
  aws dynamodb wait table-exists --table-name "$TABLE"
fi

echo "== IAM role $ROLE"
if ! aws iam get-role --role-name "$ROLE" >/dev/null 2>&1; then
  aws iam create-role --role-name "$ROLE" --assume-role-policy-document '{
    "Version":"2012-10-17","Statement":[{"Effect":"Allow","Principal":{"Service":"lambda.amazonaws.com"},"Action":"sts:AssumeRole"}]}' >/dev/null
  aws iam attach-role-policy --role-name "$ROLE" --policy-arn arn:aws:iam::aws:policy/service-role/AWSLambdaBasicExecutionRole
  sleep 10  # let the new role propagate before Lambda uses it
fi
aws iam put-role-policy --role-name "$ROLE" --policy-name state-table --policy-document "{
  \"Version\":\"2012-10-17\",\"Statement\":[{\"Effect\":\"Allow\",\"Action\":[\"dynamodb:GetItem\",\"dynamodb:PutItem\"],
  \"Resource\":\"arn:aws:dynamodb:$REGION:$ACCOUNT:table/$TABLE\"}]}"

echo "== Package"
rm -rf build/pkg build/app.zip
mkdir -p build/pkg
pip install -q -r requirements.txt --target build/deps --platform manylinux2014_x86_64 \
  --implementation cp --python-version 3.12 --only-binary=:all: --upgrade
cp -r build/deps/. build/pkg/
cp -r app.py store.py lambda_handler.py templates static build/pkg/
(cd build/pkg && zip -qr ../app.zip . -x '*/__pycache__/*' 'bin/*')

echo "== Lambda function $NAME"
if aws lambda get-function --function-name "$NAME" >/dev/null 2>&1; then
  aws lambda update-function-code --function-name "$NAME" --zip-file fileb://build/app.zip >/dev/null
  aws lambda wait function-updated-v2 --function-name "$NAME"
  aws lambda update-function-configuration --function-name "$NAME" \
    --environment "Variables={TABLE_NAME=$TABLE,PUBLIC_URL=$PUBLIC_URL}" >/dev/null
else
  aws lambda create-function --function-name "$NAME" --runtime python3.12 --architectures x86_64 \
    --handler lambda_handler.handler --memory-size 512 --timeout 15 \
    --role "arn:aws:iam::$ACCOUNT:role/$ROLE" --zip-file fileb://build/app.zip \
    --environment "Variables={TABLE_NAME=$TABLE,PUBLIC_URL=$PUBLIC_URL}" --tags project=sentinel-vision-prototype >/dev/null
fi
aws lambda wait function-updated-v2 --function-name "$NAME"

echo "== Public function URL"
if ! aws lambda get-function-url-config --function-name "$NAME" >/dev/null 2>&1; then
  aws lambda create-function-url-config --function-name "$NAME" --auth-type NONE >/dev/null
  aws lambda add-permission --function-name "$NAME" --statement-id public-url \
    --action lambda:InvokeFunctionUrl --principal '*' --function-url-auth-type NONE >/dev/null
  aws lambda add-permission --function-name "$NAME" --statement-id public-url-invoke \
    --action lambda:InvokeFunction --principal '*' --invoked-via-function-url >/dev/null
fi
URL=$(aws lambda get-function-url-config --function-name "$NAME" --query FunctionUrl --output text)
echo "Live at: $URL"
