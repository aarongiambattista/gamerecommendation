$ErrorActionPreference = "Stop"

if (-not $env:AZURE_STATIC_WEB_APP_NAME -or -not $env:AZURE_RESOURCE_GROUP) {
  Write-Host "Skipping SWA API sync: AZURE_STATIC_WEB_APP_NAME or AZURE_RESOURCE_GROUP not set."
  exit 0
}

Write-Host "Deploying static bundle + integrated Node 22 Managed Functions (/api) to production..."
$token = az staticwebapp secrets list `
  --name $env:AZURE_STATIC_WEB_APP_NAME `
  --resource-group $env:AZURE_RESOURCE_GROUP `
  --subscription $env:AZURE_SUBSCRIPTION_ID `
  --query "properties.apiKey" `
  -o tsv

if (-not $token) {
  throw "Failed to retrieve Static Web App deployment token."
}

$env:SWA_CLI_DEPLOYMENT_TOKEN = $token
try {
  swa deploy ./dist `
    --api-location ./api `
    --api-language node `
    --api-version 22 `
    --env production
} finally {
  Remove-Item Env:\SWA_CLI_DEPLOYMENT_TOKEN -ErrorAction SilentlyContinue
}
