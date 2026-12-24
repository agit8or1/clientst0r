"""Which requests the policy covers, and how they are grouped.

Every inbound API and webhook route is listed here. A request whose path
matches none of these is web traffic and is left to the site firewall.
Longer prefixes are listed first; the first match wins.
"""
from .models import SURFACE_API, SURFACE_CONNECT, SURFACE_WEBHOOK

# key -> (label, surface)
ENDPOINT_GROUPS = {
    'rest_api': ('REST API (/api/)', SURFACE_API),
    'graphql': ('GraphQL API', SURFACE_API),
    'mobile_api': ('Mobile app API', SURFACE_API),
    'integration_api': ('Rem0te integration API', SURFACE_API),
    # Own surface: the REST API mode and rules never apply (connect/source_policy.py).
    'connect_api': ('Agit8or Connect API', SURFACE_CONNECT),
    'security_webhook': ('Security vendor webhooks', SURFACE_WEBHOOK),
    'siem_webhook': ('SIEM webhooks', SURFACE_WEBHOOK),
    'distributor_webhook': ('Distributor webhooks', SURFACE_WEBHOOK),
    'payment_webhook': ('Payment provider webhooks', SURFACE_WEBHOOK),
    'accounting_webhook': ('Accounting system webhooks', SURFACE_WEBHOOK),
    'partner_webhook': ('Ticket partner webhooks', SURFACE_WEBHOOK),
    'emergency_restart': ('Emergency restart webhook', SURFACE_WEBHOOK),
    'telephony_webhook': ('Phone system webhooks', SURFACE_WEBHOOK),
}

INTEGRATIONS = {
    'rem0te': 'Rem0te',
    'agit8or_connect': 'Agit8or Connect',
    'security_vendor': 'Security vendor connections',
    'siem': 'SIEM endpoints',
    'distributor': 'Distributors',
    'stripe': 'Stripe',
    'gocardless': 'GoCardless',
    'accounting': 'QuickBooks Online / Xero',
    'ticket_partner': 'Ticket partners',
    'telephony': 'Phone system',
}

# (path prefix, endpoint group, integration)
_ROUTES = (
    ('/security/siem/webhook/', 'siem_webhook', 'siem'),
    ('/security/webhook/', 'security_webhook', 'security_vendor'),
    ('/integrations/distributors/webhooks/', 'distributor_webhook', 'distributor'),
    ('/payments/webhooks/stripe/', 'payment_webhook', 'stripe'),
    ('/payments/webhooks/gocardless/', 'payment_webhook', 'gocardless'),
    ('/integrations/accounting/webhooks/', 'accounting_webhook', 'accounting'),
    ('/psa/partners/webhook/', 'partner_webhook', 'ticket_partner'),
    ('/core/emergency-restart/', 'emergency_restart', ''),
    ('/telephony/webhooks/', 'telephony_webhook', 'telephony'),
    ('/api/integration/v1/', 'integration_api', 'rem0te'),
    ('/api/mobile/v1/', 'mobile_api', ''),
    ('/api/v2/graphql/', 'graphql', ''),
    ('/api/', 'rest_api', ''),
    ('/connect/v1/', 'connect_api', 'agit8or_connect'),
    ('/.well-known/agit8or-connect', 'connect_api', 'agit8or_connect'),
)


class Route:
    __slots__ = ('group', 'integration', 'surface')

    def __init__(self, group, integration):
        self.group = group
        self.integration = integration
        self.surface = ENDPOINT_GROUPS[group][1]

    def __repr__(self):
        return f'Route({self.group!r}, {self.integration!r})'


def classify(path):
    """The Route for an API or webhook path, or None for web pages."""
    path = path or ''
    for prefix, group, integration in _ROUTES:
        if path.startswith(prefix):
            return Route(group, integration)
    return None


def rule_target_groups():
    """Endpoint groups an API access rule may target (Connect has its own
    allowlist under Connected Applications → Network)."""
    return {k: v for k, v in ENDPOINT_GROUPS.items() if v[1] != SURFACE_CONNECT}


def rule_target_integrations():
    return {k: v for k, v in INTEGRATIONS.items() if k != 'agit8or_connect'}
