#!/usr/bin/env sh
set -e

if [ -z "$AZURE_STATIC_WEB_APP_NAME" ] || [ -z "$AZURE_RESOURCE_GROUP" ]; then
  echo "Skipping SWA API sync: AZURE_STATIC_WEB_APP_NAME or AZURE_RESOURCE_GROUP not set."
  exit 0
fi

echo "Deploying static bundle + integrated Node 22 Managed Functions (/api) to production..."
SWA_CLI_DEPLOYMENT_TOKEN=$(az staticwebapp secrets list \
  --name "$AZURE_STATIC_WEB_APP_NAME" \
  --resource-group "$AZURE_RESOURCE_GROUP" \
  --subscription "$AZURE_SUBSCRIPTION_ID" \
  --query "properties.apiKey" \
  -o tsv)
export SWA_CLI_DEPLOYMENT_TOKEN

swa deploy ./dist \
  --api-location ./api \
  --api-language node \
  --api-version 22 \
  --env production

unset SWA_CLI_DEPLOYMENT_TOKEN
