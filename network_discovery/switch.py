"""The per-install module switch for network topology from supplied data.

Stored in SystemSetting (Settings -> Integrations -> Network topology data),
off by default. While off the topology and port-map pages, the review queue,
uploads and the API refuse (404) and nothing is staged; every stored record is
kept. Phase 32 one-shot discovery imports are not governed by this switch.
"""
from __future__ import annotations

from django.http import Http404


def enabled() -> bool:
    from core.models import SystemSetting
    return bool(getattr(SystemSetting.get_settings_for_request(), 'topology_ingest_enabled', False))


def ensure_enabled():
    """Call first in a view: 404 while the module is off."""
    if not enabled():
        raise Http404('Network topology data is not turned on.')
