"""Sales-tax providers, one configuration screen each (113.15).

Framework: integrations/provider_screens.py. Each provider's credentials live
on its own MSP-wide TaxConnection (provider_type avalara / taxjar), so saving
one provider never touches the other's. The tax mode on Settings → Sales Tax
picks which one is used.
"""
from integrations.provider_screens import ProviderCategory, ProviderSpec

TAX = ProviderCategory(
    key='tax',
    label='Sales tax',
    icon='fa-percent',
    list_url='tax:settings',
    new_url='tax:provider_settings',
    intro='Each tax service has its own credentials screen. The tax mode above chooses which one calculates tax.',
    providers=(
        ProviderSpec(
            key='avalara', label='Avalara AvaTax', icon='fa-file-invoice-dollar', auth='basic',
            fields=('account_id', 'license_key', 'company_code'),
            required=('account_id', 'license_key', 'company_code'),
            secrets=('license_key',),
            labels={'account_id': 'Account ID', 'license_key': 'License key', 'company_code': 'Company code'},
            help={'account_id': 'The numeric AvaTax account ID.',
                  'license_key': 'Stored sealed and never shown again. Leave blank to keep the stored key.',
                  'company_code': 'The AvaTax company that records the transactions.'},
            summary='Avalara AvaTax calculates, commits and reports tax for each invoice.',
            key_location='AvaTax portal → Settings → License and API keys (account ID and license key); '
                         'Settings → Manage companies (company code).',
            steps=('Generate a license key in the AvaTax portal (this replaces any older key).',
                   'Enter the account ID, license key and company code and save.',
                   'Choose "Avalara AvaTax" as the tax mode, then use Test connection.'),
            docs_url='https://developer.avalara.com/avatax/',
            test_connection=True,
        ),
        ProviderSpec(
            key='taxjar', label='TaxJar', icon='fa-receipt', auth='api_token',
            fields=('api_key',),
            required=('api_key',),
            secrets=('api_key',),
            labels={'api_key': 'API token'},
            help={'api_key': 'Stored sealed and never shown again. Leave blank to keep the stored token.'},
            summary='TaxJar calculates tax and records transactions for reporting and filing.',
            key_location='TaxJar app → Account → TaxJar API (live or sandbox token).',
            steps=('Generate an API token in the TaxJar app.',
                   'Enter it and save.',
                   'Choose "TaxJar" as the tax mode, then use Test connection.'),
            docs_url='https://developers.taxjar.com/api/reference/',
            test_connection=True,
        ),
    ),
)
