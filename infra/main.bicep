targetScope = 'subscription'

@minLength(1)
@maxLength(64)
@description('Name of the environment used to derive resource group and resource names.')
param environmentName string

@minLength(1)
@description('Primary Azure region for the Static Web App (must support Microsoft.Web/staticSites).')
@allowed([
  'centralus'
  'eastus2'
  'westus2'
  'westeurope'
  'eastasia'
])
param location string

@description('SKU tier for Azure Static Web Apps.')
@allowed([
  'Free'
  'Standard'
])
param sku string = 'Free'

var resourceSuffix = take(uniqueString(subscription().id, environmentName, location), 6)
var tags = {
  'azd-env-name': environmentName
}

resource rg 'Microsoft.Resources/resourceGroups@2024-03-01' = {
  name: 'rg-${environmentName}'
  location: location
  tags: tags
}

module staticWebApp 'br/public:avm/res/web/static-site:0.9.6' = {
  name: 'static-web-app-deployment'
  scope: rg
  params: {
    name: 'stapp-nextplay-${resourceSuffix}'
    location: location
    sku: sku
    enableTelemetry: true
    tags: union(tags, {
      'azd-service-name': 'web'
    })
  }
}

output AZURE_RESOURCE_GROUP string = rg.name
output AZURE_STATIC_WEB_APP_NAME string = staticWebApp.outputs.name
output WEB_URL string = 'https://${staticWebApp.outputs.defaultHostname}'
