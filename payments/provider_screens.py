"""Payment gateways, one configuration screen each (owner request 2026-12-09).

Framework: integrations/provider_screens.py. Connections are always the
MSP's own (platform-owned).
"""
from integrations.provider_screens import ProviderCategory, ProviderSpec

COMMON = ('name', 'provider_type', 'is_active', 'sync_enabled', 'secret_key', 'webhook_secret',
          'portal_payments_enabled', 'autopay_enabled', 'autopay_lead_days', 'autopay_max_attempts',
          'autopay_retry_days', 'failure_notify_email')

PAYMENTS = ProviderCategory(
    key='payments',
    label='Payment gateway',
    icon='fa-credit-card',
    list_url='payments:index',
    new_url='payments:connection_provider_new',
    edit_url='payments:connection_edit',
    intro='The gateway only collects: invoices stay here and payments are recorded on the invoice. Each gateway '
          'has its own setup screen.',
    providers=(
        ProviderSpec(
            key='stripe', label='Stripe', icon='fa-credit-card',
            auth='api_key',
            fields=('secret_key', 'publishable_key', 'webhook_secret'),
            required=('name', 'secret_key'),
            secrets=('secret_key', 'webhook_secret'),
            labels={'secret_key': 'Secret or restricted key', 'publishable_key': 'Publishable key (optional)'},
            help={'secret_key': 'sk_live_... or a restricted key (rk_...). Test mode follows the key (sk_test_...). '
                                'Blank keeps the stored value.',
                  'publishable_key': 'Kept for reference; checkout runs on Stripe\'s hosted pages.',
                  'webhook_secret': 'The endpoint\'s signing secret (whsec_...). Blank keeps the stored value.'},
            summary='Card and ACH payments through Stripe hosted checkout, with autopay.',
            key_location='Stripe Dashboard → Developers → API keys (secret or restricted key); Developers → '
                         'Webhooks → your endpoint → Signing secret.',
            steps=('Create a restricted key (or use the secret key) in the Stripe Dashboard.',
                   'Save the connection with the key; the webhook URL appears on this screen.',
                   'Add that URL as a webhook endpoint in Stripe and paste its signing secret here.',
                   'Check credentials, then turn on live collection.'),
            docs_url='https://docs.stripe.com/keys',
            webhook='Events are verified with the endpoint signing secret (Stripe-Signature).',
            test_connection=True,
        ),
        ProviderSpec(
            key='gocardless', label='GoCardless', icon='fa-building-columns',
            auth='api_token',
            fields=('secret_key', 'environment', 'webhook_secret'),
            required=('name', 'secret_key'),
            secrets=('secret_key', 'webhook_secret'),
            labels={'secret_key': 'Access token', 'environment': 'Environment'},
            help={'secret_key': 'A read-write access token. Blank keeps the stored value.',
                  'environment': 'Sandbox uses api-sandbox.gocardless.com; Live uses api.gocardless.com.',
                  'webhook_secret': 'The webhook endpoint\'s secret. Blank keeps the stored value.'},
            summary='Direct Debit and ACH bank payments through GoCardless, with autopay.',
            key_location='GoCardless Dashboard → Developers → Create → Access token (and Webhook endpoint for '
                         'its secret).',
            steps=('Create an access token in the GoCardless Dashboard (sandbox first).',
                   'Save the connection with the token and environment; the webhook URL appears on this screen.',
                   'Create a webhook endpoint with that URL and paste its secret here.',
                   'Check credentials, then turn on live collection.'),
            docs_url='https://developer.gocardless.com/getting-started/api/making-your-first-request',
            webhook='Events are verified with the endpoint secret (Webhook-Signature).',
            test_connection=True,
        ),
    ),
)
