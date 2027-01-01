"""Is the module, a feature, a customer or a site on? Fails closed (158).

The global switch overrides everything below it. The emergency stop refuses
collection, assessments and integration activity whatever the switches say. It
also refuses drafts with AI (assist.write) and holds messages (hold_messages);
pages of both stay readable. What it stops and what goes on is written down for
people in templates/crypto_security/_stop_effect.html.
"""
from __future__ import annotations

from .models import SWITCH_KEYS, CryptoSecuritySettings, ScopeSwitch

ACTIVITY_SWITCHES = frozenset({'collection_enabled', 'integrations_enabled', 'scheduled_assessments_enabled',
                               'standards_updates_enabled'})


def module_enabled() -> bool:
    from core.models import SystemSetting
    try:
        return bool(SystemSetting.get_settings_for_request().crypto_security_enabled)
    except Exception:  # noqa: BLE001 - unreadable settings mean off
        return False


def suspended() -> bool:
    return CryptoSecuritySettings.get().suspended_at is not None


def hold_messages():
    """Called by a message on its way out. While the stop is on it waits in the
    delivery outbox; whether it is still wanted is checked when it goes out."""
    if suspended():
        from core.delivery_outbox import Hold
        raise Hold('Waiting: the emergency stop of Cryptographic Security is on.')


def feature_enabled(switch: str) -> bool:
    if switch not in SWITCH_KEYS:
        raise ValueError(f'unknown Cryptographic Security switch {switch!r}')
    if not module_enabled():
        return False
    row = CryptoSecuritySettings.get()
    if switch in ACTIVITY_SWITCHES and row.suspended_at is not None:
        return False
    if switch == 'ai_enabled':
        from core.models import SystemSetting
        if not getattr(SystemSetting.get_settings_for_request(), 'psa_ai_enabled', False):
            return False
    return bool(getattr(row, switch))


def scope_enabled(organization_id) -> bool:
    """The module is on and switched on for this customer."""
    return bool(organization_id) and module_enabled() and ScopeSwitch.objects.filter(
        organization_id=organization_id, site_key=0, enabled=True).exists()


def switched_off_asset_ids(organization_id) -> set:
    """Assets at a site that is switched off (an asset at several sites is off
    when one of them is)."""
    from customer360.sites import site_asset_ids
    rows = ScopeSwitch.objects.filter(organization_id=organization_id, enabled=False).exclude(
        site_key=0).select_related('organization', 'location')
    return {pk for row in rows for pk in site_asset_ids(row.organization, row.location)}
