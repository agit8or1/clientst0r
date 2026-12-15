"""Vendor warranty lookup adapters (73.5: the only warranty lookup path).

Callers use `integrations.warranty_lookup`, which picks the connection
(`WarrantyConnection`, the single credential store) and the adapter here.
"""
from .base import BaseWarrantyProvider as BaseWarrantyProvider, WarrantyProviderError as WarrantyProviderError
from .dell import DellWarrantyProvider
from .hp import HPWarrantyProvider
from .hpe import HPEWarrantyProvider
from .lenovo import LenovoWarrantyProvider


PROVIDER_REGISTRY = {
    'dell': DellWarrantyProvider,
    'hp': HPWarrantyProvider,
    'hpe': HPEWarrantyProvider,
    'lenovo': LenovoWarrantyProvider,
}


def get_warranty_provider(connection):
    cls = PROVIDER_REGISTRY.get(connection.provider_type)
    if cls is None:
        return None
    return cls(connection)
