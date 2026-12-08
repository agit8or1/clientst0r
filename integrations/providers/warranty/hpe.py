"""HPE (Hewlett Packard Enterprise) servers and storage.

HPE does not offer a self-service warranty lookup API that Clientst0r can
call with partner credentials, so this adapter is registered only to say so:
HPE assets are matched here (never sent to the HP Inc. API, which does not
know HPE serials) and reported as needing a manual expiry date.
"""
from __future__ import annotations

from typing import Any, Dict

from .base import BaseWarrantyProvider, result


class HPEWarrantyProvider(BaseWarrantyProvider):
    provider_type = 'hpe'
    provider_name = 'HPE Support Center'
    DEFAULT_BASE_URL = 'https://support.hpe.com'
    supported = False

    def test_connection(self) -> bool:
        return False

    def lookup_warranty(self, serial_number: str) -> Dict[str, Any]:
        return result(error='HPE has no warranty lookup API available to Clientst0r; '
                            'enter the expiry date on the asset.')
