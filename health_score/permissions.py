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


def hidden_requirements_reader(user):
    """hidden_requirements(user, client, config) for many clients: the parts
    that do not depend on the client (staff standing, the MSP-wide
    profitability permission, whether the threat module is on) are read once
    (152.73). Same answers as hidden_requirements for every client."""
    staff = is_msp_staff(user)
    from django.apps import apps
    module_on = False
    if apps.is_installed('threat_exposure'):
        from threat_exposure import access
        module_on = access.module_enabled()
    billing_perms = ('billing_view_invoices', 'reports_view_financial')
    if staff:
        profit_hidden = not has_msp_wide_perm(user, 'view_profitability')
        from integrations.rmm_visibility import can_see_rmm_data
        from accounts.permission_utils import orgs_with_perm, user_has_perm_any_org
        # Fast answers that agree with user_has_org_perm: no grant holds
        # either permission anywhere -> hidden everywhere; a customer listed
        # by orgs_with_perm (None = all) -> held there. Anything else is
        # asked per customer as before.
        billing_nowhere = not user.is_superuser and not any(user_has_perm_any_org(user, p) for p in billing_perms)
        billing_sure = [orgs_with_perm(user, p) for p in billing_perms] if not billing_nowhere else []

    def billing_held(client):
        if user.is_superuser:
            return True
        if billing_nowhere:
            return False
        pk = getattr(client, 'pk', client)
        if any(ids is None or pk in ids for ids in billing_sure):
            return True
        return any(user_has_org_perm(user, client, p) for p in billing_perms)

    def read(client, config=None):
        if config is None:
            from .models import HealthScoreConfig
            config = HealthScoreConfig.for_client(client)
        threat_on = module_on and bool(config.include_threat_exposure)
        if not staff:
            return {'billing', 'profitability'} | ({'threat'} if threat_on else set())
        hidden = set()
        if not billing_held(client):
            hidden.add('billing')
        if profit_hidden:
            hidden.add('profitability')
        if not can_see_rmm_data(user, client):
            hidden.add('rmm')
        if threat_on and not _can_see_threat(user, client):
            hidden.add('threat')
        return hidden
    return read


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
