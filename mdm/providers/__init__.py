"""MDM provider registry.

Only providers built against official API documentation are registered.
Mosyle is listed but unavailable: no official API documentation was found
(roadmap Phase 106 blocker), so it has no client and cannot sync.
"""
from .abm import AbmProvider
from .android import AndroidProvider
from .base import BaseMdmProvider, DeviceInfo, ProviderError, TestResult
from .intune import IntuneProvider
from .jamf import JamfProvider
from .kandji import KandjiProvider

MDM_PROVIDER_REGISTRY = {
    'intune': IntuneProvider,
    'jamf': JamfProvider,
    'kandji': KandjiProvider,
    'abm': AbmProvider,
    'android': AndroidProvider,
}
UNAVAILABLE = {
    'mosyle': 'Mosyle cannot be connected yet: no official Mosyle API documentation has been obtained.',
}

# Which connection fields each provider uses (forms + docs).
PROVIDER_FIELDS = {
    'intune': {'account_ref': 'Directory (tenant) ID', 'secrets': ('client_id', 'client_secret')},
    'jamf': {'base_url': 'Jamf Pro URL', 'secrets': ('client_id', 'client_secret')},
    'kandji': {'account_ref': 'Kandji subdomain', 'region': True, 'secrets': ('api_token',)},
    'abm': {'secrets': ('client_id', 'key_id', 'private_key')},
    'android': {'account_ref': 'Enterprise ID (customer) or Cloud project ID (MSP-wide)',
                'secrets': ('service_account_json',)},
}


def get_mdm_provider(connection):
    if connection.provider in UNAVAILABLE:
        raise ProviderError(UNAVAILABLE[connection.provider], 'configuration_error')
    cls = MDM_PROVIDER_REGISTRY.get(connection.provider)
    if cls is None:
        raise ProviderError(f'Unknown MDM provider "{connection.provider}".', 'configuration_error')
    return cls(connection)


__all__ = ['BaseMdmProvider', 'DeviceInfo', 'ProviderError', 'TestResult', 'MDM_PROVIDER_REGISTRY',
           'UNAVAILABLE', 'PROVIDER_FIELDS', 'get_mdm_provider']
