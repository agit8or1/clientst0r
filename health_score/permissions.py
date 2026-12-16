"""Who sees what. The full score is for MSP staff only, and only for clients
the user can reach. Customers see a reduced summary in the portal only when
an administrator turns it on (portal_views.py, roadmap 78.6).
Money signals need the billing / financial permission and margin needs
`view_profitability` (see `hidden_requirements`). Changing weights needs
`manage_health_score_settings`."""
from __future__ import annotations

from reports.access import has_msp_wide_perm
from accounts.permission_utils import user_has_org_perm, user_has_perm
from core.tenancy import accessible_org_ids
from psa.visibility import is_msp_staff

SETTINGS_PERM = 'manage_health_score_settings'


def can_use(request):
    """MSP staff only; customer users never."""
    return is_msp_staff(request.user)


def client_ids(request):
    """Client organization ids this request may see health for (None = all)."""
    if not can_use(request):
        return set()
    return accessible_org_ids(request)


def can_view_client(request, client):
    if not can_use(request):
        return False
    allowed = accessible_org_ids(request)
    return allowed is None or client.pk in allowed


def hidden_requirements(user, client, config=None):
    """Signal requirements (`Signal.requires`) this user may not see for
    `client`: 'billing' (invoices, renewals, payments: billing_view_invoices
    or reports_view_financial at the client) and 'profitability' (labour cost
    and margin: the MSP-wide view_profitability permission, staff only).
    `config`: the HealthScoreConfig that applies to `client`, when the caller
    already loaded it (saves a query per client in lists)."""
    hidden = set()
    if not is_msp_staff(user):
        return {'billing', 'profitability'} | ({'threat'} if threat_component_on(client, config) else set())
    if not (user.is_superuser or user_has_org_perm(user, client, 'billing_view_invoices')
            or user_has_org_perm(user, client, 'reports_view_financial')):
        hidden.add('billing')
    if not has_msp_wide_perm(user, 'view_profitability'):
        hidden.add('profitability')
    # RMM-derived signals (device names, alert counts) follow the RMM data
    # rule (integrations.rmm_visibility), like the RMM pages themselves.
    from integrations.rmm_visibility import can_see_rmm_data
    if not can_see_rmm_data(user, client):
        hidden.add('rmm')
    # 118.27: while the optional Threat & Exposure component is part of the
    # computation it follows the module's own permission (threat_view_scores at
    # the customer); while it is off it is not part of the methodology at all.
    if threat_component_on(client, config) and not _can_see_threat(user, client):
        hidden.add('threat')
    return hidden


def threat_component_on(client, config=None):
    """True while the Threat & Exposure module is on and the health score
    configuration that applies to `client` includes its component."""
    from django.apps import apps
    if not apps.is_installed('threat_exposure'):
        return False
    from threat_exposure import access
    if not access.module_enabled():
        return False
    from .models import HealthScoreConfig
    if config is None:
        config = HealthScoreConfig.for_client(client)
    return bool(config.include_threat_exposure)


def _can_see_threat(user, client):
    from threat_exposure import access
    return access.has_perm(user, client, 'threat_view_scores')


def can_manage_settings(user, client=None):
    if not is_msp_staff(user):
        return False
    if client is not None:
        return user_has_org_perm(user, client, SETTINGS_PERM)
    return user.is_superuser or user_has_perm(user, SETTINGS_PERM)
