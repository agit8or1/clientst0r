"""115.13: is one OPTIONAL AI part of Service Intelligence allowed to run?

    from service_intelligence.switches import ai_feature_enabled
    if ai_feature_enabled('response_analysis', organization=ticket.organization):
        ...

True only when all of these hold:
  * the master AI switch (SystemSetting.psa_ai_enabled, read through
    core.ai_gate) is on;
  * the named switch on ServiceIntelligenceSettings is on;
  * the customer (core.Organization) is not excluded.

Unreadable settings answer False (fail closed); an unknown switch name raises
ValueError, because it is a programming error. Non-AI parts
(communication rules, checklists, process flows, closure requirements,
templates) must never call this: they work with AI switched off.
"""
from __future__ import annotations

import logging

logger = logging.getLogger('service_intelligence.switches')


def ai_switch_names():
    from .models import ServiceIntelligenceSettings
    return ServiceIntelligenceSettings.AI_SWITCHES


def ai_feature_enabled(name: str, organization=None) -> bool:
    from core.ai_gate import ai_features_enabled

    from .models import ServiceIntelligenceSettings

    if name not in ServiceIntelligenceSettings.AI_SWITCHES:
        raise ValueError(f'Unknown Service Intelligence AI switch: {name!r}')
    if not ai_features_enabled():
        return False
    try:
        si = ServiceIntelligenceSettings.load()
        if not getattr(si, name, False):
            return False
        if organization is not None and si.is_saved:
            org_id = getattr(organization, 'pk', organization)
            if si.excluded_customers.filter(pk=org_id).exists():
                return False
    except Exception:  # noqa: BLE001 — unreadable settings: AI stays off
        logger.warning('Could not read Service Intelligence settings; treating %s as off', name)
        return False
    return True
