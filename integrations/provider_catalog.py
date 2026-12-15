"""Provider screens of the integrations app's categories.

See integrations/provider_screens.py for the framework. Each category lists
every provider type of its model; a type without an implementation is
``available=False`` (shown on the picker as "not supported yet", never with an
Add button).
"""
from .provider_screens import ProviderCategory, ProviderSpec


# ---------------------------------------------------------------------------
# Accounting (AccountingConnection)
# ---------------------------------------------------------------------------

_ACCOUNTING_COMMON = ('name', 'organization', 'is_active', 'sync_enabled', 'default_tax_rate',
                      'client_id', 'client_secret', 'payment_account_code', 'webhook_key')

ACCOUNTING = ProviderCategory(
    key='accounting',
    label='Accounting',
    icon='fa-calculator',
    list_url='integrations:accounting_list',
    new_url='integrations:accounting_provider_new',
    edit_url='integrations:accounting_edit',
    intro='Invoices, payments and customers are pushed to the accounting system. Pick the system you use; '
          'each one has its own setup screen.',
    labels={
        'client_id': 'Client ID',
        'client_secret': 'Client secret',
        'payment_account_code': 'Payment bank account',
        'webhook_key': 'Webhook key',
    },
    providers=(
        ProviderSpec(
            key='quickbooks_online', label='QuickBooks Online', icon='fa-book',
            auth='oauth2',
            fields=_ACCOUNTING_COMMON + ('default_item_id', 'item_mappings'),
            required=('name', 'client_id', 'client_secret'),
            secrets=('client_id', 'client_secret', 'webhook_key'),
            labels={
                'payment_account_code': 'Refund account id',
                'webhook_key': 'Webhook verifier token',
            },
            help={
                'payment_account_code': 'QuickBooks Online account id refunds are paid from (used with the '
                                        'default item). Refunds are not posted until it is set.',
                'webhook_key': 'The verifier token shown on the Webhooks page of your app in the Intuit '
                               'developer portal.',
                'client_id': 'From Keys & credentials of your app (use the Production keys for a live company).',
            },
            summary='Push invoices, payments and customers to a QuickBooks Online company.',
            key_location='Intuit developer portal → your app → Keys & credentials (Client ID and Client Secret).',
            steps=(
                'Create an app in the Intuit developer portal with the Accounting scope.',
                'Add the redirect URI shown above to the app\'s Redirect URIs.',
                'Paste the Client ID and Client Secret here and save.',
                'Click Connect on the connection and choose the company; its realm id is stored for you.',
                'Map GL codes to QuickBooks items (or set a default item), then test with sandbox data before '
                'allowing live push.',
            ),
            docs_url='https://developer.intuit.com/app/developer/qbo/docs/develop/authentication-and-authorization/oauth-2.0',
            webhook='Optional. Intuit signs each delivery with the verifier token (HMAC-SHA256); invoices voided '
                    'or paid in QuickBooks arrive within minutes.',
            test_connection=True,
        ),
        ProviderSpec(
            key='xero', label='Xero', icon='fa-scale-balanced',
            auth='oauth2',
            fields=_ACCOUNTING_COMMON,
            required=('name', 'client_id', 'client_secret'),
            secrets=('client_id', 'client_secret', 'webhook_key'),
            labels={
                'payment_account_code': 'Payment bank account code',
                'webhook_key': 'Webhooks key',
            },
            help={
                'payment_account_code': 'Code of the Xero bank account payments and refunds are recorded '
                                        'against. Payments are not pushed until it is set.',
                'webhook_key': 'The webhooks key of your app (My Apps → your app → Webhooks).',
                'client_id': 'From My Apps → your app → Configuration.',
            },
            summary='Push invoices, payments and contacts to a Xero organisation.',
            key_location='Xero developer portal → My Apps → your app → Configuration (Client id; generate a '
                         'secret there).',
            steps=(
                'Create a Web app in the Xero developer portal.',
                'Add the redirect URI shown above as the app\'s redirect URI.',
                'Paste the Client id and Client secret here and save.',
                'Click Connect and authorise the organisation; its tenant id is stored for you (the first '
                'organisation you authorise is used).',
                'Set the payment bank account code, then test before allowing live push.',
            ),
            docs_url='https://developer.xero.com/documentation/guides/oauth2/auth-flow/',
            webhook='Optional. Xero signs each delivery with the webhooks key (HMAC-SHA256); unsigned posts are '
                    'refused.',
            test_connection=True,
        ),
        ProviderSpec(key='freshbooks', label='FreshBooks', icon='fa-book-open', auth='oauth2', available=False),
        ProviderSpec(key='wave', label='Wave Accounting', icon='fa-water', auth='oauth2', available=False),
        ProviderSpec(key='zoho_books', label='Zoho Books', icon='fa-book', auth='oauth2', available=False),
        ProviderSpec(key='sage_business_cloud', label='Sage Business Cloud', icon='fa-leaf', auth='oauth2',
                     available=False),
    ),
)


# ---------------------------------------------------------------------------
# Distributors (DistributorConnection)
# ---------------------------------------------------------------------------

_DIST_COMMON = ('name', 'organization', 'base_url', 'client_id', 'client_secret', 'webhook_secret',
                'is_active', 'sync_enabled')

DISTRIBUTORS = ProviderCategory(
    key='distributors',
    label='Distributors',
    icon='fa-warehouse',
    list_url='integrations:distributor_list',
    new_url='integrations:distributor_provider_new',
    edit_url='integrations:distributor_edit',
    intro='Pricing, stock and ordering from distributors. Each distributor has its own setup screen.',
    labels={
        'client_id': 'Client ID',
        'client_secret': 'Client secret',
        'customer_number': 'Customer number',
        'country': 'Country code',
        'base_url': 'API base URL',
        'webhook_secret': 'Webhook signing secret',
    },
    providers=(
        ProviderSpec(
            key='ingram_xvantage', label='Ingram Micro Xvantage', icon='fa-boxes-stacked',
            auth='oauth2_client_credentials',
            fields=_DIST_COMMON + ('customer_number', 'country'),
            required=('name', 'client_id', 'client_secret', 'customer_number'),
            secrets=('client_id', 'client_secret', 'customer_number', 'webhook_secret'),
            labels={'customer_number': 'Ingram customer (reseller) number'},
            help={
                'base_url': 'Blank uses https://api.ingrammicro.com:443. Use the sandbox host while testing.',
                'country': 'Two-letter country code of your Ingram account (sent as IM-CountryCode; default US).',
                'webhook_secret': 'The secret Ingram signs webhook deliveries with (X-Hub-Signature).',
            },
            placeholders={'base_url': 'https://api.ingrammicro.com:443'},
            summary='Catalog, price and availability, stock and orders from Ingram Micro.',
            key_location='Ingram Micro developer portal → My Apps → your app (Consumer key and secret); the '
                         'customer number is on your Ingram reseller account.',
            steps=(
                'Create an app in the Ingram Micro developer portal and subscribe it to the Reseller APIs.',
                'Paste the consumer key (client ID), secret and your customer number here.',
                'Save, then copy the webhook URL shown once and add it to the app\'s webhook settings.',
                'Use Test and a price lookup before allowing live order placement.',
            ),
            docs_url='https://developer.ingrammicro.com/reseller',
            webhook='Order and stock events are verified with the signing secret (HMAC-SHA256) at a URL issued '
                    'once per connection.',
            test_connection=True,
        ),
        ProviderSpec(
            key='synnex', label='TD Synnex', icon='fa-truck-ramp-box',
            auth='oauth2_client_credentials',
            fields=_DIST_COMMON + ('customer_number', 'country'),
            required=('name', 'client_id', 'client_secret', 'customer_number'),
            secrets=('client_id', 'client_secret', 'customer_number', 'webhook_secret'),
            labels={'customer_number': 'TD Synnex customer number'},
            help={
                'base_url': 'Blank uses https://apis.tdsynnex.com.',
                'country': 'Two-letter country code of your TD Synnex account (sent as Country-Code; default US).',
                'webhook_secret': 'The secret TD Synnex signs deliveries with (X-TDS-Signature).',
            },
            placeholders={'base_url': 'https://apis.tdsynnex.com'},
            summary='Price and availability and orders through the TD Synnex Stellr API.',
            key_location='TD Synnex developer portal → your application (client ID and secret); the customer '
                         'number is on your TD Synnex account.',
            steps=(
                'Request Stellr API access and create an application in the TD Synnex developer portal.',
                'Paste the client ID, secret and customer number here and save.',
                'Copy the webhook URL shown once into the portal\'s webhook settings.',
                'Test before allowing live order placement.',
            ),
            docs_url='https://developer.tdsynnex.com',
            webhook='Deliveries are verified with the signing secret (HMAC-SHA256) at a URL issued once per '
                    'connection.',
            test_connection=True,
        ),
        ProviderSpec(
            key='pax8', label='Pax8', icon='fa-cloud',
            auth='oauth2_client_credentials',
            fields=_DIST_COMMON,
            required=('name', 'client_id', 'client_secret'),
            secrets=('client_id', 'client_secret', 'webhook_secret'),
            help={
                'base_url': 'Blank uses https://api.pax8.com.',
                'webhook_secret': 'The secret Pax8 signs webhook deliveries with.',
            },
            placeholders={'base_url': 'https://api.pax8.com'},
            summary='Cloud product catalog, pricing and subscription orders from Pax8.',
            key_location='Pax8 → Integrations → API credentials (client ID and secret).',
            steps=(
                'Create API credentials in Pax8 (Integrations → API).',
                'Paste the client ID and secret here and save.',
                'Copy the webhook URL shown once into Pax8\'s webhook settings.',
                'Test before allowing live order placement.',
            ),
            docs_url='https://devx.pax8.com/',
            webhook='Subscription and order events are verified with the signing secret (HMAC-SHA256) at a URL '
                    'issued once per connection.',
            test_connection=True,
        ),
        ProviderSpec(key='d_and_h', label='D&H Distributing', icon='fa-warehouse', available=False),
        ProviderSpec(key='scansource', label='ScanSource', icon='fa-warehouse', available=False),
        ProviderSpec(key='qbs', label='QBS Software', icon='fa-warehouse', available=False),
        ProviderSpec(key='westcoast', label='Westcoast', icon='fa-warehouse', available=False),
    ),
)


# ---------------------------------------------------------------------------
# Warranty lookups (WarrantyConnection)
# ---------------------------------------------------------------------------

WARRANTY = ProviderCategory(
    key='warranty',
    label='Warranty lookups',
    icon='fa-shield-alt',
    list_url='integrations:warranty_list',
    new_url='integrations:warranty_provider_new',
    edit_url='integrations:warranty_edit',
    intro='One connection per hardware vendor. A customer\'s own connection is used for that customer\'s assets; '
          'otherwise the platform connection for the vendor is used.',
    labels={'client_id': 'Client ID', 'client_secret': 'Client secret', 'api_key': 'API key'},
    providers=(
        ProviderSpec(
            key='dell', label='Dell TechDirect Warranty', icon='fa-laptop',
            auth='oauth2_client_credentials',
            fields=('name', 'organization', 'is_active', 'client_id', 'client_secret', 'api_key'),
            required=('name',),
            secrets=('client_secret', 'api_key'),
            labels={'api_key': 'Legacy API key'},
            help={'client_id': 'OAuth client from TechDirect (used with the client secret).',
                  'api_key': 'Only for an older Dell API key; used when no OAuth client is set.'},
            summary='Warranty end dates and service level for Dell service tags.',
            key_location='Dell TechDirect → APIs → your Warranty API key set (Client ID and Client Secret).',
            steps=('Request Warranty API access in TechDirect and wait for approval.',
                   'Paste the Client ID and Client Secret here (or a legacy API key).',
                   'Save, then test with one service tag from the list.'),
            docs_url='https://techdirect.dell.com/',
            test_connection=True,
        ),
        ProviderSpec(
            key='hp', label='HP Inc. Warranty', icon='fa-laptop',
            auth='oauth2_client_credentials',
            fields=('name', 'organization', 'is_active', 'client_id', 'client_secret'),
            required=('name', 'client_id', 'client_secret'),
            secrets=('client_secret',),
            summary='Warranty status of HP Inc. devices by serial number.',
            key_location='HP developer portal → your app subscribed to the Warranty API (key and secret).',
            steps=('Subscribe an app to the HP Warranty API in the HP developer portal.',
                   'Paste its client ID and secret here and save.',
                   'Test with one serial number from the list.'),
            docs_url='https://developers.hp.com/',
            test_connection=True,
        ),
        ProviderSpec(
            key='lenovo', label='Lenovo Support Warranty', icon='fa-laptop',
            auth='api_token',
            fields=('name', 'organization', 'is_active', 'client_id'),
            required=('name', 'client_id'),
            secrets=(),
            labels={'client_id': 'ClientID token'},
            help={'client_id': 'The ClientID token Lenovo issues for the Support API (sent as the ClientID header).'},
            summary='Warranty dates for Lenovo serial numbers.',
            key_location='Issued by Lenovo on request (Lenovo partner or support contact).',
            steps=('Ask Lenovo for a Support API ClientID token.',
                   'Paste it here and save.',
                   'Test with one serial number from the list.'),
            test_connection=True,
        ),
        ProviderSpec(
            key='hpe', label='HPE (manual dates)', icon='fa-server', auth='none',
            fields=('name', 'organization', 'is_active'),
            required=('name',),
            summary='HPE offers no lookup API: warranty dates are entered on the asset by hand.',
            steps=('Save a connection so HPE assets show where their warranty dates come from.',),
        ),
        ProviderSpec(
            key='manual', label='Manual / external', icon='fa-pen-to-square', auth='none',
            fields=('name', 'organization', 'is_active'),
            required=('name',),
            summary='No automation: warranty dates are kept by hand or by another system.',
        ),
    ),
)


# ---------------------------------------------------------------------------
# PSA (PSAConnection + PSAConnectionForm). Field names are form field names;
# ``fields`` lists the credential inputs in screen order.
# ---------------------------------------------------------------------------

PSA = ProviderCategory(
    key='psa',
    label='PSA',
    icon='fa-ticket',
    list_url='integrations:psa_new',
    new_url='integrations:psa_provider_new',
    edit_url='integrations:integration_edit',
    intro='Companies, contacts and tickets are synced from your PSA. Pick your PSA; each one has its own setup '
          'screen with only the credentials it uses.',
    providers=(
        ProviderSpec(
            key='connectwise_manage', label='ConnectWise Manage', icon='fa-ticket',
            auth='basic',
            fields=('cw_company_id', 'cw_client_id', 'cw_public_key', 'cw_private_key'),
            required=('cw_company_id', 'cw_client_id', 'cw_public_key', 'cw_private_key'),
            secrets=('cw_private_key',),
            help={'base_url': 'Your ConnectWise site, for example https://na.myconnectwise.net (the API path '
                              'is added for you).',
                  'cw_client_id': 'The clientId of your integrator registration (developer portal).'},
            placeholders={'base_url': 'https://na.myconnectwise.net'},
            summary='Companies, contacts and service tickets from ConnectWise Manage.',
            key_location='ConnectWise Manage → System → Members → API Members → your API member → API Keys '
                         '(public and private key); the clientId comes from the ConnectWise developer portal.',
            steps=('Create an API member with a security role that can read companies, contacts and tickets.',
                   'Generate an API key pair for that member.',
                   'Register for a clientId in the ConnectWise developer portal.',
                   'Enter your company ID, the keys, the clientId and your site URL, then save and test.'),
            docs_url='https://developer.connectwise.com/Getting_Started',
            test_connection=True,
        ),
        ProviderSpec(
            key='autotask', label='Autotask PSA', icon='fa-ticket',
            auth='api_key_secret',
            fields=('at_username', 'at_secret', 'at_integration_code'),
            required=('at_username', 'at_secret', 'at_integration_code'),
            secrets=('at_secret',),
            help={'base_url': 'Your zone\'s REST endpoint including /atservicesrest, for example '
                              'https://webservices5.autotask.net/atservicesrest.'},
            placeholders={'base_url': 'https://webservices5.autotask.net/atservicesrest'},
            summary='Companies, contacts and tickets from Autotask PSA.',
            key_location='Autotask → Admin → Resources (Users) → an API-only user (username, secret and the '
                         'API tracking identifier).',
            steps=('Create an API-only user in Autotask with the API User (system) security level.',
                   'Copy its username, secret and API tracking identifier (integration code).',
                   'Find your zone\'s web services URL and enter it as the base URL.',
                   'Save, then test the connection.'),
            docs_url='https://ww4.autotask.net/help/DeveloperHelp/Content/APIs/REST/General_Topics/REST_API_Home.htm',
            test_connection=True,
        ),
        ProviderSpec(
            key='halo_psa', label='HaloPSA', icon='fa-ticket',
            auth='oauth2_client_credentials',
            fields=('halo_client_id', 'halo_client_secret', 'halo_tenant'),
            required=('halo_client_id', 'halo_client_secret'),
            secrets=('halo_client_secret',),
            help={'base_url': 'Your HaloPSA URL, for example https://yourcompany.halopsa.com.',
                  'halo_tenant': 'Only for hosted multi-tenant instances; leave blank otherwise.'},
            placeholders={'base_url': 'https://yourcompany.halopsa.com'},
            summary='Clients, users and tickets from HaloPSA over its OAuth API.',
            key_location='HaloPSA → Configuration → Integrations → HaloPSA API → View Applications → New '
                         '(Client ID and Secret, authentication method Client ID and Secret).',
            steps=('Create an API application with Client ID and Secret authentication and the "all" scope '
                   '(read permissions are enough).',
                   'Paste the Client ID and Secret here with your HaloPSA URL.',
                   'Save, then test the connection.'),
            docs_url='https://haloitsm.com/guides/api-authentication/',
            test_connection=True,
        ),
        ProviderSpec(
            key='kaseya_bms', label='Kaseya BMS', icon='fa-ticket',
            auth='api_token',
            fields=('kaseya_api_key',),
            required=('kaseya_api_key',),
            secrets=('kaseya_api_key',),
            help={'base_url': 'Your Kaseya BMS instance URL.'},
            summary='Accounts, contacts and tickets from Kaseya BMS.',
            key_location='Created by a Kaseya BMS administrator for API access (see Kaseya BMS API documentation).',
            steps=('Create an API key in Kaseya BMS.', 'Paste it here with your instance URL and save.',
                   'Test the connection.'),
            test_connection=True,
        ),
        ProviderSpec(
            key='syncro', label='Syncro', icon='fa-ticket',
            auth='api_token',
            fields=('syncro_api_key',),
            required=('syncro_api_key',),
            secrets=('syncro_api_key',),
            help={'base_url': 'Your Syncro address including the subdomain, for example '
                              'https://yourcompany.syncromsp.com.'},
            placeholders={'base_url': 'https://yourcompany.syncromsp.com'},
            summary='Customers, contacts and tickets from Syncro.',
            key_location='Syncro → Admin → API Tokens → New Token (custom permissions).',
            steps=('Create an API token with read access to customers, contacts and tickets.',
                   'Enter your Syncro address (https://yourcompany.syncromsp.com) and the token, then save.',
                   'Test the connection.'),
            docs_url='https://api-docs.syncromsp.com/',
            test_connection=True,
        ),
        ProviderSpec(
            key='freshservice', label='Freshservice', icon='fa-ticket',
            auth='api_key',
            fields=('fresh_api_key',),
            required=('fresh_api_key',),
            secrets=('fresh_api_key',),
            help={'base_url': 'Your Freshservice address, for example https://yourcompany.freshservice.com.'},
            placeholders={'base_url': 'https://yourcompany.freshservice.com'},
            summary='Departments, requesters and tickets from Freshservice.',
            key_location='Freshservice → your profile (top right) → Profile Settings → Your API Key.',
            steps=('Copy the API key of an agent with access to the data you want synced.',
                   'Enter your Freshservice address and the key, then save.', 'Test the connection.'),
            docs_url='https://api.freshservice.com/',
            test_connection=True,
        ),
        ProviderSpec(
            key='zendesk', label='Zendesk', icon='fa-ticket',
            auth='api_token',
            fields=('zendesk_email', 'zendesk_api_token'),
            required=('zendesk_email', 'zendesk_api_token'),
            secrets=('zendesk_api_token',),
            help={'base_url': 'Your Zendesk address, for example https://yourcompany.zendesk.com.',
                  'zendesk_email': 'The agent the token acts as (sent as email/token).'},
            placeholders={'base_url': 'https://yourcompany.zendesk.com'},
            summary='Organizations, users and tickets from Zendesk.',
            key_location='Zendesk Admin Center → Apps and integrations → APIs → Zendesk API → Settings '
                         '(enable token access, add an API token).',
            steps=('Enable token access and add an API token in the Admin Center.',
                   'Enter your Zendesk address, the agent email and the token, then save.',
                   'Test the connection.'),
            docs_url='https://developer.zendesk.com/api-reference/',
            test_connection=True,
        ),
        ProviderSpec(
            key='itflow', label='ITFlow', icon='fa-ticket',
            auth='api_key',
            fields=('itflow_api_key',),
            required=('itflow_api_key',),
            secrets=('itflow_api_key',),
            help={'base_url': 'Your ITFlow address, for example https://yourdomain.com/itflow (the /api/v1 '
                              'path is added for you).'},
            placeholders={'base_url': 'https://itflow.example.com'},
            summary='Clients, contacts and tickets from ITFlow.',
            key_location='ITFlow → Settings → API Keys.',
            steps=('Generate an API key in ITFlow (Settings → API Keys).',
                   'Enter your ITFlow address and the key, then save.', 'Test the connection.'),
            docs_url='https://docs.itflow.org/api',
            test_connection=True,
        ),
        ProviderSpec(
            key='rangermsp', label='RangerMSP', icon='fa-ticket',
            auth='api_token',
            fields=('ranger_api_key',),
            required=('ranger_api_key',),
            secrets=('ranger_api_key',),
            help={'base_url': 'Your RangerMSP API address (https://api.commitcrm.com for the hosted service).'},
            placeholders={'base_url': 'https://api.commitcrm.com'},
            summary='Accounts, contacts and tickets from RangerMSP (CommitCRM).',
            key_location='Issued for your RangerMSP account\'s API access (see the RangerMSP API documentation).',
            steps=('Create an API key in RangerMSP.', 'Enter the API address and the key, then save.',
                   'Test the connection.'),
            docs_url='https://www.rangermsp.com/api',
            test_connection=True,
        ),
        ProviderSpec(
            key='alga_psa', label='Alga PSA', icon='fa-ticket',
            auth='api_key',
            fields=('alga_api_key', 'alga_tenant_id'),
            required=('alga_api_key', 'alga_tenant_id'),
            secrets=('alga_api_key',),
            help={'base_url': 'Your Alga PSA address (https://algapsa.com or your self-hosted URL).',
                  'alga_tenant_id': 'Your tenant (organization) UUID, sent as x-tenant-id.'},
            placeholders={'base_url': 'https://algapsa.com'},
            summary='Clients, contacts and tickets from Alga PSA.',
            key_location='Created in Alga PSA settings (API key); the tenant ID is your organization\'s UUID.',
            steps=('Create an API key in Alga PSA.', 'Enter the address, the key and your tenant ID, then save.',
                   'Test the connection.'),
            docs_url='https://github.com/Nine-Minds/alga-psa',
            test_connection=True,
        ),
    ),
)


# ---------------------------------------------------------------------------
# RMM (RMMConnection + RMMConnectionForm). ``fields`` lists the credential
# inputs; the ticket integration pairing is on every RMM's screen.
# ---------------------------------------------------------------------------

RMM = ProviderCategory(
    key='rmm',
    label='RMM',
    icon='fa-desktop',
    list_url='integrations:rmm_new',
    new_url='integrations:rmm_provider_new',
    edit_url='integrations:rmm_edit',
    intro='Devices, alerts and software are synced from your RMM. Pick your RMM; each one has its own setup '
          'screen with only the credentials it uses.',
    providers=(
        ProviderSpec(
            key='atera', label='Atera', icon='fa-desktop',
            auth='api_key',
            fields=('atera_api_key',),
            required=('atera_api_key',),
            secrets=('atera_api_key',),
            help={'base_url': 'Atera\'s API address: https://app.atera.com/api.'},
            placeholders={'base_url': 'https://app.atera.com/api'},
            summary='Devices, alerts and customers from Atera.',
            key_location='Atera → Admin → Data management → API (your X-API-KEY).',
            steps=('Copy the API key from Atera\'s API settings.',
                   'Paste it here, keep the base URL https://app.atera.com/api, and save.',
                   'Run a sync from the connection page.'),
            docs_url='https://support.atera.com/hc/en-us/articles/360011027680-Atera-API-Introduction',
        ),
        ProviderSpec(
            key='connectwise_automate', label='ConnectWise Automate', icon='fa-desktop',
            auth='basic',
            fields=('cwa_username', 'cwa_password'),
            required=('cwa_username', 'cwa_password'),
            secrets=('cwa_password',),
            help={'base_url': 'Your Automate server, for example https://automate.example.com (the /cwa/api/v1 '
                              'path is added for you).'},
            placeholders={'base_url': 'https://automate.example.com'},
            summary='Computers, alerts and clients from ConnectWise Automate.',
            key_location='An Automate user for the API (Automate → System → Users), with read permissions.',
            steps=('Create an Automate user for the integration with read access to computers and clients.',
                   'Enter your Automate server as the base URL and the user\'s credentials, then save.',
                   'Run a sync from the connection page.'),
            docs_url='https://docs.connectwise.com/ConnectWise_Automate/ConnectWise_Automate_Documentation/070/050',
        ),
        ProviderSpec(
            key='datto_rmm', label='Datto RMM', icon='fa-desktop',
            auth='api_key_secret',
            fields=('datto_api_key', 'datto_api_secret'),
            required=('datto_api_key', 'datto_api_secret'),
            secrets=('datto_api_key', 'datto_api_secret'),
            help={'base_url': 'Your platform\'s API URL, for example https://concord-api.centrastage.net '
                              '(shown next to the API keys).'},
            placeholders={'base_url': 'https://concord-api.centrastage.net'},
            summary='Devices, alerts and sites from Datto RMM.',
            key_location='Datto RMM → Setup → Users → your API user → Generate API Keys (also shows the API URL).',
            steps=('Enable API access (Setup → Global Settings → Access Control).',
                   'Generate an API key and secret for an API user.',
                   'Enter the API URL, key and secret here, then save.',
                   'Run a sync from the connection page.'),
            docs_url='https://help.aem.autotask.com/en/Content/2SETUP/APIv2.htm',
        ),
        ProviderSpec(
            key='ninjaone', label='NinjaOne', icon='fa-desktop',
            auth='oauth2',
            fields=('ninja_client_id', 'ninja_client_secret', 'ninja_refresh_token'),
            required=('ninja_client_id', 'ninja_client_secret'),
            secrets=('ninja_client_secret', 'ninja_refresh_token'),
            help={'base_url': 'Your NinjaOne region, for example https://app.ninjarmm.com or '
                              'https://eu.ninjarmm.com.'},
            placeholders={'base_url': 'https://app.ninjarmm.com'},
            summary='Devices, alerts and organizations from NinjaOne.',
            key_location='NinjaOne → Administration → Apps → API → Client App IDs.',
            steps=('Create an API client app in NinjaOne (Administration → Apps → API) with the '
                   'API Services (machine-to-machine) platform, the Monitoring scope and the client '
                   'credentials grant.',
                   'Enter your region URL, the client ID and the client secret, then save. A refresh token is '
                   'only needed for an app that uses the authorization code flow.',
                   'Run a sync from the connection page.'),
            docs_url='https://eu.ninjarmm.com/apidocs-beta/',
        ),
        ProviderSpec(
            key='rem0te', label='Rem0te', icon='fa-display',
            auth='api_token',
            fields=('rem0te_api_key',),
            required=('rem0te_api_key',),
            secrets=('rem0te_api_key',),
            help={'base_url': 'Your Rem0te address, for example https://remote.example.com.'},
            placeholders={'base_url': 'https://remote.example.com'},
            summary='Computers from Rem0te for one customer\'s business (one connection per customer).',
            key_location='Rem0te → Administration → API Keys, for this customer\'s business, with the '
                         'computers:read scope.',
            steps=('Open the customer (a Rem0te connection always belongs to one customer, never the platform).',
                   'Create an API key in Rem0te for that customer\'s business with the computers:read scope.',
                   'Enter your Rem0te address and the key, then save.',
                   'Optional: pair it for tickets with Rem0te\'s audience and public signing key (below), or use '
                   'the guided Rem0te setup.'),
        ),
        ProviderSpec(
            key='tactical_rmm', label='Tactical RMM', icon='fa-desktop',
            auth='api_key',
            fields=('tactical_api_key',),
            required=('tactical_api_key',),
            secrets=('tactical_api_key',),
            help={'base_url': 'Your Tactical RMM API address, for example https://api.rmm.example.com.',
                  'console_base_url': 'Your Tactical RMM web console (for "Open in" links), for example '
                                      'https://rmm.example.com.'},
            placeholders={'base_url': 'https://api.rmm.example.com'},
            summary='Agents, alerts and clients from a Tactical RMM server.',
            key_location='Tactical RMM → Settings → Global Settings → API Keys.',
            steps=('Generate an API key in Tactical RMM (Settings → Global Settings → API Keys).',
                   'Enter the API address, the web console address and the key, then save.',
                   'Run a sync from the connection page.'),
            docs_url='https://docs.tacticalrmm.com/api/',
        ),
    ),
)


# 63.23: policy assignment support per RMM provider (mdm.policy_assignment.SUPPORT
# keeps the notes). Rem0te's contract has no route for it; for the other RMMs
# Clientst0r records requests but has no sandbox-verified assignment call.
def _rmm_with_actions(category):
    from dataclasses import replace
    return replace(category, providers=tuple(
        replace(p, actions={'Policy assignment': 'not offered' if p.key == 'rem0te' else 'not verified'})
        if p.available else p for p in category.providers))


RMM = _rmm_with_actions(RMM)
