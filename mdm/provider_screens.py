"""MDM providers, one configuration screen each (owner request 2026-12-09).

Framework: integrations/provider_screens.py. The fields follow
mdm.providers.PROVIDER_FIELDS (what each client reads).
"""
from integrations.provider_screens import ProviderCategory, ProviderSpec

# On every MDM screen.
COMMON = ('name', 'provider', 'organization', 'credentials_expire_on', 'sync_interval_minutes', 'active')

MDM = ProviderCategory(
    key='mdm',
    provider_attr='provider',
    label='MDM',
    icon='fa-mobile-screen',
    list_url='mdm:connection_list',
    new_url='mdm:connection_provider_new',
    edit_url='mdm:connection_edit',
    intro='Read-only device inventory and compliance from your device management platforms. Each one has its own '
          'setup screen with the least-privilege credentials it needs.',
    providers=(
        ProviderSpec(
            key='intune', label='Microsoft Intune', icon='fa-laptop',
            auth='oauth2_client_credentials',
            fields=('account_ref', 'client_id', 'client_secret'),
            required=('account_ref', 'client_id', 'client_secret'),
            secrets=('client_secret',),
            labels={'account_ref': 'Directory (tenant) ID'},
            help={'account_ref': 'The customer tenant\'s Directory (tenant) ID from Microsoft Entra ID.'},
            summary='Managed devices (with Entra ID devices) from a customer\'s Microsoft Intune tenant.',
            key_location='Microsoft Entra admin center → App registrations → your app (Application (client) ID; '
                         'Certificates & secrets for the secret).',
            steps=('Register an app in the customer\'s tenant.',
                   'Grant application permission DeviceManagementManagedDevices.Read.All (optionally '
                   'Device.Read.All) and have the customer\'s administrator grant admin consent.',
                   'Enter the tenant ID, client ID and secret here; the connection is tested on save.'),
            docs_url='https://learn.microsoft.com/graph/api/resources/intune-devices-manageddevice',
            test_connection=True,
        ),
        ProviderSpec(
            key='jamf', label='Jamf Pro', icon='fa-apple-whole',
            auth='oauth2_client_credentials',
            fields=('base_url', 'allow_private_address', 'client_id', 'client_secret'),
            required=('base_url', 'client_id', 'client_secret'),
            secrets=('client_secret',),
            labels={'base_url': 'Jamf Pro URL'},
            help={'base_url': 'https:// address of the Jamf Pro server, for example https://example.jamfcloud.com.'},
            placeholders={'base_url': 'https://example.jamfcloud.com'},
            summary='Computers and mobile devices from Jamf Pro.',
            key_location='Jamf Pro → Settings → System → API roles and clients.',
            steps=('Create an API role with "Read Computers" and "Read Mobile Devices".',
                   'Create an API client with that role and generate a client secret.',
                   'Enter the server URL, client ID and secret here; the connection is tested on save.'),
            docs_url='https://developer.jamf.com/jamf-pro/docs/client-credentials',
            test_connection=True,
        ),
        ProviderSpec(
            key='kandji', label='Kandji', icon='fa-apple-whole',
            auth='api_token',
            fields=('account_ref', 'region', 'api_token'),
            required=('account_ref', 'api_token'),
            secrets=('api_token',),
            labels={'account_ref': 'Kandji subdomain'},
            help={'account_ref': 'The subdomain of your Kandji tenant (the part before .kandji.io).'},
            summary='Apple devices from Kandji.',
            key_location='Kandji → Settings → Access → API Token.',
            steps=('Create an API token with only the device list, details and status permissions.',
                   'Enter your subdomain, region and the token; the connection is tested on save.'),
            docs_url='https://api-docs.kandji.io/',
            test_connection=True,
        ),
        ProviderSpec(
            key='abm', label='Apple Business Manager', icon='fa-apple-whole',
            auth='oauth2_client_credentials',
            fields=('client_id', 'key_id', 'private_key'),
            required=('client_id', 'key_id', 'private_key'),
            secrets=('private_key',),
            summary='Device assignments and coverage from Apple Business Manager.',
            key_location='Apple Business Manager → your account → Preferences → API (client ID, key ID and the '
                         'private key .pem you download once).',
            steps=('Create an API account with view permissions and download its private key.',
                   'Enter the client ID, key ID and paste the private key; the connection is tested on save.'),
            docs_url='https://developer.apple.com/documentation/apple-school-and-business-manager-api',
            test_connection=True,
        ),
        ProviderSpec(
            key='android', label='Android Enterprise', icon='fa-mobile-screen-button',
            auth='api_key',
            fields=('account_ref', 'service_account_json'),
            required=('account_ref', 'service_account_json'),
            secrets=('service_account_json',),
            labels={'account_ref': 'Enterprise ID (customer) or Cloud project ID (MSP-wide)'},
            summary='Devices from the Android Management API (customer enterprise or MSP-wide project).',
            key_location='Google Cloud console → IAM & Admin → Service accounts → your account → Keys (JSON).',
            steps=('Create a service account with the Android Management User role and a JSON key.',
                   'For one customer enter its enterprise ID; MSP-wide enter the Cloud project ID and map each '
                   'enterprise to a customer afterwards.',
                   'Paste the JSON key; the connection is tested on save. The API has only a manage scope, so '
                   'access is kept read-only here.'),
            docs_url='https://developers.google.com/android/management',
            test_connection=True,
        ),
        ProviderSpec(key='mosyle', label='Mosyle', icon='fa-apple-whole', available=False),
    ),
)


def _with_actions(category):
    """63.23: each provider's policy assignment support, from
    mdm.policy_assignment.SUPPORT (never "verified" without a sandbox check)."""
    from dataclasses import replace
    from .policy_assignment import support_for
    return replace(category, providers=tuple(
        replace(p, actions={'Policy assignment': support_for('mdm', p.key)['label'].lower()})
        for p in category.providers))


MDM = _with_actions(MDM)
