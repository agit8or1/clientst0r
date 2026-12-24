"""Security vendors, one configuration screen each (owner request 2026-12-09).

Framework: integrations/provider_screens.py. Every vendor delivers alerts
through the connection's signed webhook today; a vendor only gets the API
fields (base URL, credentials, polling) once a working adapter exists
(security_alerts.capabilities.polls_api), so no screen asks for credentials
that nothing uses. Stored values of hidden fields are kept.
"""
from integrations.provider_screens import ProviderCategory, ProviderSpec

from .capabilities import WEBHOOK_FIELDS, polls_api
from .models import SecurityVendorConnection

COMMON = ('name', 'provider', 'client_org', 'is_active', 'require_signature', 'signature_required_from', 'notes')
API_FIELDS = ('base_url', 'credentials_encrypted', 'poll_interval_minutes', 'sync_enabled')

# Which dashboard category a vendor's alerts belong to.
VENDOR_CATEGORY = {
    'crowdstrike_falcon': 'edr', 'sentinelone': 'edr', 'defender': 'edr', 'sophos_central': 'edr',
    'huntress': 'edr', 'threatlocker': 'edr',
    'bitdefender': 'av', 'webroot': 'av', 'malwarebytes': 'av', 'eset': 'av',
    'fortinet': 'firewall', 'palo_alto': 'firewall', 'sonicwall': 'firewall', 'meraki_mx': 'firewall',
    'sophos_xg': 'firewall', 'pfsense': 'firewall',
}
_ICON = {'edr': 'fa-shield-halved', 'av': 'fa-virus-slash', 'firewall': 'fa-fire'}
_CATEGORY_LABEL = dict(SecurityVendorConnection.PROVIDER_CATEGORIES)


# Vendors with a working API adapter: how to create the credentials (84.5).
API_SETUP = {
    'defender': {
        'key_location': ('In Microsoft Entra ID, register an application, add the WindowsDefenderATP API '
                         'application permissions Alert.Read.All (alerts), and Machine.ReadWrite.All plus '
                         'Machine.Isolate only if isolation requests will be used; grant admin consent and create '
                         'a client secret. Paste {"tenant_id": "…", "client_id": "…", "client_secret": "…"} as '
                         'the credentials (stored encrypted, never shown again). Leave the base URL empty for '
                         'https://api.security.microsoft.com or give your regional api host.'),
        'steps': ('Register the app and grant the permissions above.',
                  'Save the connection with the credentials JSON, then Test.',
                  'Switch on scheduled polling when the test succeeds (it is off by default).',
                  ('Optionally allow endpoint actions: isolation requests then still need an approval per '
                   'request, and Defender executes them.')),
    },
}


def _spec(key, label):
    cat = VENDOR_CATEGORY.get(key, 'edr')
    api = polls_api(key)
    setup = API_SETUP.get(key) if api else None
    if setup:
        return ProviderSpec(
            key=key, label=label, icon=_ICON[cat], auth='api_key',
            fields=('base_url', 'credentials_encrypted', 'poll_interval_minutes', 'api_polling_enabled',
                    'endpoint_actions_enabled'),
            secrets=('credentials_encrypted',),
            summary=f'{_CATEGORY_LABEL[cat]} alerts from {label}, polled from its API (off until switched on) '
                    f'or received through the signed webhook.',
            key_location=setup['key_location'], steps=setup['steps'],
            webhook='Alerts can also arrive through the signed webhook; the same alert id is stored once.',
            test_connection=True,
        )
    return ProviderSpec(
        key=key, label=label, icon=_ICON[cat],
        auth='api_key' if api else 'webhook',
        fields=API_FIELDS if api else (),
        secrets=('credentials_encrypted',) if api else (),
        summary=f'{_CATEGORY_LABEL[cat]} alerts from {label}'
                + ('' if api else ', received through the connection\'s signed webhook (no API integration yet).'),
        key_location=('' if api else
                      f'No {label} credentials are needed: point a {label} notification rule (or a relay) at '
                      f'this connection\'s webhook URL and sign each post with its secret.'),
        steps=('Save the connection; the webhook URL and secret are shown once.',
               f'In {label}, send alerts to that URL as JSON with {WEBHOOK_FIELDS}.',
               'Sign each post with HMAC-SHA256 of the body using the secret, in the X-Cst0r-Signature header.'),
        webhook='Alerts arrive through the signed webhook and enter the triage queue.',
        test_connection=api,
    )


SECURITY = ProviderCategory(
    key='security_vendors',
    label='Security vendor',
    provider_attr='provider',
    icon='fa-shield-halved',
    list_url='security_alerts:connection_list',
    new_url='security_alerts:connection_provider_new',
    edit_url='security_alerts:connection_edit',
    intro='Bring EDR, antivirus and firewall alerts into the triage queue. Each vendor has its own setup screen.',
    providers=tuple(_spec(k, l) for k, l in SecurityVendorConnection.PROVIDER_CHOICES),
)
