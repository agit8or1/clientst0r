"""Access checks and helpers shared by the integration views.

integrations.views.common: moved verbatim from integrations/views.py (roadmap 153.71).
"""
from django.shortcuts import render
from django.contrib import messages
from core.middleware import get_request_organization
from django.core.exceptions import PermissionDenied
from ..models import RMMConnection, UnifiConnection, OmadaConnection, GrandstreamConnection
from django.conf import settings
from ..ownership import connection_queryset, owner_choices
import logging


logger = logging.getLogger('integrations')


def _rem0te_summary(conn):
    """The Rem0te pairing status for a Rem0te RMM connection, else None."""
    if not isinstance(conn, RMMConnection) or conn.provider_type != 'rem0te':
        return None
    from ..rem0te import health as rem0te_health
    return rem0te_health.summary(conn)


def psa_staff_only(view_func):
    """Synced PSA companies, contacts and tickets come from the MSP's own
    PSA (owners, resources, agreements, billing fields; the raw provider
    JSON is shown on the detail pages). MSP technician tooling, like RMM:
    customer users got them until this release through integrations_view."""
    from functools import wraps

    @wraps(view_func)
    def wrapper(request, *args, **kwargs):
        from psa.visibility import is_msp_staff
        if not is_msp_staff(request.user):
            raise PermissionDenied('Synced PSA data is available to MSP staff only.')
        # 64.8: integrations_view_synced_psa at the selected customer (derived
        # from integrations_view for existing roles).
        from accounts.permission_utils import staff_holds_at
        org = get_request_organization(request)
        if not staff_holds_at(request.user, getattr(org, 'pk', None), 'integrations_view_synced_psa'):
            from accounts.role_audit import record_denied
            record_denied(request, 'integrations_view_synced_psa', organization=org)
            raise PermissionDenied("You don't have the 'integrations_view_synced_psa' permission here.")
        return view_func(request, *args, **kwargs)
    return wrapper


def rmm_staff_only(view_func):
    """RMM pages (devices, software, alerts, console links, connections,
    sync) are MSP technician tooling. Customer users get 403 on every one of
    them, whatever role they hold at their own organization; the same rule
    is enforced by URL prefix in accounts.middleware.SectionPermissionMiddleware."""
    from functools import wraps

    @wraps(view_func)
    def wrapper(request, *args, **kwargs):
        from psa.visibility import is_msp_staff
        if not is_msp_staff(request.user):
            raise PermissionDenied('RMM pages are available to MSP staff only.')
        return view_func(request, *args, **kwargs)
    return wrapper


def _platform_suppliers(request, org):
    """Platform-owned connections that supply this customer's mapped data,
    for the read-only note on a customer's Integrations page. Names are shown
    to MSP staff; a customer user sees only the kind of integration. No
    credential, setting or link to the connection is exposed."""
    from core.utils import descendant_org_ids
    from psa.visibility import is_msp_staff
    from ..models import (AccountingCustomerLink, NetworkAssetLink, PSACompany, RMMDevice)
    ids = descendant_org_ids(org)
    found = []  # (category, connection name)
    try:
        for name in (RMMDevice.objects.filter(organization_id__in=ids, connection__organization__isnull=True,
                                              ownership_status=RMMDevice.OWNERSHIP_RESOLVED)
                     .values_list('connection__name', flat=True).distinct()):
            found.append(('RMM', name))
        for name in (PSACompany.objects.filter(organization_id__in=ids, connection__organization__isnull=True)
                     .values_list('connection__name', flat=True).distinct()):
            found.append(('PSA', name))
        network = (('unifi', UnifiConnection, 'UniFi'), ('omada', OmadaConnection, 'Omada'),
                   ('grandstream', GrandstreamConnection, 'Grandstream'))
        # Every network source's links in one query (was one per source).
        linked = {source: set() for source, _model, _label in network}
        for source, conn_id in (NetworkAssetLink.objects.filter(organization_id__in=ids, source__in=list(linked))
                                .values_list('source', 'connection_id')):
            linked[source].add(conn_id)
        for source, model, label in network:
            conn_ids = linked[source]
            for name in (model.objects.filter(pk__in=conn_ids, organization__isnull=True)
                         .values_list('name', flat=True)):
                found.append((label, name))
        for name in (AccountingCustomerLink.objects.filter(client_org_id__in=ids,
                                                           connection__organization__isnull=True)
                     .values_list('connection__name', flat=True).distinct()):
            found.append(('Accounting', name))
    except Exception:
        logger.debug('platform supplier note unavailable', exc_info=True)
        return []
    if is_msp_staff(request.user):
        return [{'category': c, 'name': n} for c, n in sorted(set(found))]
    return [{'category': c, 'name': ''} for c in sorted({c for c, _ in found})]


def __reverse_safe(url_name, pk):
    """Internal: reverse a URL name with `pk`, returning None if not registered."""
    from django.urls import reverse, NoReverseMatch
    try:
        return reverse(url_name, args=[pk])
    except NoReverseMatch:
        return None


def _encryption_error_message(request, e):
    # Handle APP_MASTER_KEY errors - usually means Gunicorn isn't loading .env
    error_msg = str(e)
    if 'Invalid APP_MASTER_KEY format' in error_msg or 'base64' in error_msg.lower() or 'padding' in error_msg.lower():
        messages.error(
            request,
            "🔐 <strong>Encryption Configuration Error</strong><br><br>"
            "The Gunicorn service is not loading your .env file with the APP_MASTER_KEY. "
            "This is a common setup issue that's easy to fix!<br><br>"
            "<strong>Quick Fix:</strong><br>"
            f"<code>cd {settings.BASE_DIR}<br>"
            "./scripts/fix_gunicorn_env.sh</code><br><br>"
            "<strong>Or run diagnostic to see what's wrong:</strong><br>"
            "<code>./diagnose_gunicorn_fix.sh</code><br><br>"
            "This will configure Gunicorn to load environment variables from your .env file. "
            "See <a href='https://github.com/agit8or1/clientst0r/issues/4' target='_blank'>Issue #4</a> for details.",
            extra_tags='safe'
        )
    else:
        messages.error(request, f"Encryption error: {error_msg}")


def _owner_choices_for(request, org):
    """Owner options on a create form: only in global view, where only
    platform administrators get this far."""
    return owner_choices(request.user) if org is None else None


def _provider_picker(request, category, model):
    """A category's provider picker page for categories without a list page
    of their own (PSA, RMM): the connections this request may see, under
    their provider's tile."""
    rows = list(connection_queryset(request, model, 'read').order_by('name'))
    return render(request, 'integrations/provider_picker.html', {
        'category': category,
        'provider_tiles': category.tiles(rows),
    })
