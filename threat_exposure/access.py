"""The one access helper of Threat & Exposure Assessment (118.2).

Every view, API, export, report, search source and background job of the
module goes through these functions; none checks a permission or a customer
on its own. They sit on the existing helpers (accounts.permission_utils,
psa.visibility.is_msp_staff) and add the module rules:

* the module switch (core.SystemSetting.threat_exposure_enabled, default off):
  while it is off nothing is reachable and jobs do nothing, but no data is
  deleted;
* MSP staff (superusers and User Type Staff, never the Django `is_staff`
  flag alone) hold a permission at a customer through one grant that covers
  the whole customer (accounts.permission_utils.orgs_with_perm), so a
  technician scoped to customer A never reaches customer B;
* customer users hold only CUSTOMER_KEYS, only at their own customers and
  only while "Customer-facing risk visibility" is on;
* install-wide configuration (settings, weights, templates) needs the
  permission for every customer (staff_holds_everywhere) or a superuser.

API
  module_enabled() -> bool
  feature_enabled(switch) -> bool          module on and the settings switch on
                                           (AI switches also need psa_ai_enabled)
  has_perm(user, organization, perm) -> bool
  org_ids(user, perm) -> None | set[int]    None = every customer
  scope_queryset(qs, user, perm, field='organization') -> QuerySet
  can_access(user, obj, perm, field='organization') -> bool
  get_object_or_404(model_or_qs, user, perm, field='organization', **lookup)
  can_manage_install(user, perm) -> bool   install-wide configuration
  require_module(view)                     404 while the module is off
  require_org_perm(perm, org_kwarg='org_id')   view decorator: org from the URL
  require_install_perm(perm)               view decorator: install-wide pages

Threat intelligence (Phase 119, 119.2)
  INTEL_* permission and switch constants (PROGRAM section 6 / 7)
  intel_feature_enabled(switch) -> bool    module, threat_intel_enabled, the switch
                                           and the Phase 118 switch it also needs
  holds_anywhere(user, perm) -> bool       perm at one customer or more
  require_intel_perm(perm, switch=INTEL_SWITCH)
                                           view decorator: install-wide intelligence
                                           pages (404 while off, 403 without perm
                                           anywhere); request.threat_org_ids holds
                                           the viewer's customers (None = all)
"""
from __future__ import annotations

from functools import wraps

from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.http import Http404
from django.shortcuts import get_object_or_404 as _get_or_404

MODULE_SWITCH = 'threat_exposure_enabled'
CUSTOMER_KEYS = frozenset({'threat_view_scores', 'threat_view_history'})
DEFAULT_PERM = 'threat_view_scores'

# --- 119.2: threat intelligence (Phase 119) --------------------------------------------
INTEL_SWITCH = 'threat_intel_enabled'
INTEL_VIEW_PERM = 'threat_view_intel'                       # view public intelligence
INTEL_MANAGE_SOURCES_PERM = 'threat_manage_intel_sources'   # sources and feeds (install-wide)
INTEL_MANAGE_CATALOG_PERM = 'threat_manage_catalog'         # product mappings and review queue
INTEL_MANAGE_WATCHLISTS_PERM = 'threat_manage_watchlists'
INTEL_CONFIRM_PERM = 'threat_confirm_applicability'         # confirmed affected (with verification)
INTEL_NOT_AFFECTED_PERM = 'threat_mark_not_affected'
INTEL_CAMPAIGNS_PERM = 'threat_manage_campaigns'
INTEL_RUN_SYNC_PERM = 'threat_run_sync'
INTEL_PERMS = (INTEL_VIEW_PERM, INTEL_MANAGE_SOURCES_PERM, INTEL_MANAGE_CATALOG_PERM, INTEL_MANAGE_WATCHLISTS_PERM,
               INTEL_CONFIRM_PERM, INTEL_NOT_AFFECTED_PERM, INTEL_CAMPAIGNS_PERM, INTEL_RUN_SYNC_PERM)
# Reused Phase 118 keys (PROGRAM section 6): customer impact, restricted evidence, integrations,
# verify remediation, tickets, exceptions, alerts, reports, export, AI, module settings.
INTEL_IMPACT_PERM = 'threat_view_details'
INTEL_SENSITIVE_PERM = 'threat_view_sensitive'


def _system_settings():
    from core.models import SystemSetting
    return SystemSetting.get_settings_for_request()


def module_enabled() -> bool:
    """Fails closed: an unreadable settings row means off."""
    try:
        return bool(getattr(_system_settings(), MODULE_SWITCH, False))
    except Exception:
        return False


def ai_available() -> bool:
    """OPTIONAL AI master switch (psa_ai_enabled)."""
    try:
        return bool(getattr(_system_settings(), 'psa_ai_enabled', False))
    except Exception:
        return False


def module_settings():
    from .models import ThreatExposureSettings
    return ThreatExposureSettings.get()


def feature_enabled(switch: str) -> bool:
    from .models.config import AI_SWITCHES, FEATURE_SWITCHES
    if switch not in {f for f, _l, _d in FEATURE_SWITCHES}:
        raise ValueError(f'unknown Threat & Exposure switch {switch!r}')
    if not module_enabled():
        return False
    if switch in AI_SWITCHES and not ai_available():
        return False
    return bool(getattr(module_settings(), switch, False))


def intel_feature_enabled(switch: str = INTEL_SWITCH) -> bool:
    """119.2: a Phase 119 switch is effective only while the module and
    "Threat intelligence" are on, plus the Phase 118 switch it builds on
    (models.config.INTEL_SWITCH_REQUIRES). Fails closed."""
    from .models.config import INTEL_SWITCH_REQUIRES
    if not feature_enabled(INTEL_SWITCH):
        return False
    if switch != INTEL_SWITCH and not feature_enabled(switch):
        return False
    return all(feature_enabled(s) for s in INTEL_SWITCH_REQUIRES.get(switch, ()))


def _active(user):
    return bool(user is not None and getattr(user, 'is_authenticated', False) and getattr(user, 'is_active', False))


def is_msp_staff(user) -> bool:
    from psa.visibility import is_msp_staff as _staff
    return _staff(user)


def _customer_may(perm):
    return perm in CUSTOMER_KEYS and feature_enabled('customer_visibility_enabled')


def has_perm(user, organization, perm: str) -> bool:
    """`perm` for `user` at one customer (an Organization or pk)."""
    if not _active(user) or not module_enabled():
        return False
    if organization is None:
        return False
    if user.is_superuser:
        return True
    from accounts.permission_utils import has_perm_for_org, user_has_org_perm
    if is_msp_staff(user):
        return has_perm_for_org(user, organization, perm)
    return _customer_may(perm) and user_has_org_perm(user, organization, perm)


def org_ids(user, perm: str = DEFAULT_PERM):
    """Customers where `user` holds `perm` (None = every customer)."""
    if not _active(user) or not module_enabled():
        return set()
    if user.is_superuser:
        return None
    from accounts.permission_utils import orgs_with_perm
    if is_msp_staff(user):
        return orgs_with_perm(user, perm)
    if not _customer_may(perm):
        return set()
    allowed = orgs_with_perm(user, perm)
    if allowed is None:  # pragma: no cover - a customer user never reaches every customer
        return set()
    return allowed


def scope_queryset(qs, user, perm: str = DEFAULT_PERM, field: str = 'organization'):
    allowed = org_ids(user, perm)
    if allowed is None:
        return qs
    return qs.filter(**{f'{field}_id__in': allowed})


def can_access(user, obj, perm: str = DEFAULT_PERM, field: str = 'organization') -> bool:
    org_id = getattr(obj, f'{field}_id', None)
    return org_id is not None and has_perm(user, org_id, perm)


def get_object_or_404(model_or_qs, user, perm: str = DEFAULT_PERM, field: str = 'organization', **lookup):
    """The record, or 404 when it does not exist or the user may not see it
    (a record of another customer is indistinguishable from a missing one)."""
    qs = model_or_qs if hasattr(model_or_qs, 'filter') and not isinstance(model_or_qs, type) \
        else model_or_qs._default_manager.all()
    return _get_or_404(scope_queryset(qs, user, perm, field), **lookup)


def holds_anywhere(user, perm: str) -> bool:
    """119.2: `perm` at one customer or more (install-wide intelligence pages)."""
    allowed = org_ids(user, perm)
    return allowed is None or bool(allowed)


def can_manage_install(user, perm: str) -> bool:
    """Install-wide configuration: superusers, or MSP staff holding `perm`
    for every customer."""
    if not _active(user) or not module_enabled():
        return False
    if user.is_superuser:
        return True
    from accounts.permission_utils import staff_holds_everywhere
    return is_msp_staff(user) and staff_holds_everywhere(user, perm)


# --- view decorators -----------------------------------------------------------------

def require_module(view):
    @wraps(view)
    def wrapped(request, *args, **kwargs):
        if not module_enabled():
            raise Http404('Threat & Exposure Assessment is turned off.')
        return view(request, *args, **kwargs)
    return wrapped


def require_org_perm(perm: str, org_kwarg: str = 'org_id'):
    """Login, module on, and `perm` at the customer named by the URL; the
    view receives `request.threat_org`."""
    def decorator(view):
        @login_required
        @wraps(view)
        def wrapped(request, *args, **kwargs):
            if not module_enabled():
                raise Http404('Threat & Exposure Assessment is turned off.')
            from core.models import Organization
            org = _get_or_404(Organization, pk=kwargs.get(org_kwarg))
            if not has_perm(request.user, org, perm):
                raise Http404('No such customer.')
            request.threat_org = org
            return view(request, *args, **kwargs)
        return wrapped
    return decorator


def require_install_perm(perm: str):
    """Login, module on, and `perm` for every customer (or superuser)."""
    def decorator(view):
        @login_required
        @wraps(view)
        def wrapped(request, *args, **kwargs):
            if not module_enabled():
                raise Http404('Threat & Exposure Assessment is turned off.')
            if not can_manage_install(request.user, perm):
                raise PermissionDenied('This needs the %s permission for every customer.' % perm)
            return view(request, *args, **kwargs)
        return wrapped
    return decorator


def require_intel_perm(perm: str = INTEL_VIEW_PERM, switch: str = INTEL_SWITCH):
    """119.2: login, module on, "Threat intelligence" (and `switch`) on (404
    otherwise, so a switched-off area is indistinguishable from a missing
    one), and `perm` at one customer or more (403). The view receives
    `request.threat_org_ids` (None = every customer): every count, list and
    export on the page is limited to it (PROGRAM section 6, aggregate rule)."""
    def decorator(view):
        @login_required
        @wraps(view)
        def wrapped(request, *args, **kwargs):
            if not intel_feature_enabled(switch):
                raise Http404('Threat intelligence is turned off.')
            allowed = org_ids(request.user, perm)
            if not (allowed is None or allowed):
                raise PermissionDenied('This needs the %s permission.' % perm)
            request.threat_org_ids = allowed
            return view(request, *args, **kwargs)
        return wrapped
    return decorator
