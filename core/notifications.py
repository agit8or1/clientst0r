"""The top bar's notification bell.

There is no general notification model. The bell adds up counts the app
already keeps, each computed with the same checks as the page it links to,
so a number never points at a page the user cannot open:

* PSA approvals waiting for staff (psa.views.approval_list: PSA on, MSP
  staff; tenant scope as on the page; customer sign-offs excluded, staff
  cannot decide those);
* RMM approval requests another technician raised that this user is
  qualified to decide (rmm_permissions.views.approvals: a technician;
  rmm_permissions.approvals.open_for + refusal);
* unread secure notes (core.securenotes_views.secure_note_inbox: the
  module on; the inbox's own query);
* ticket reminders that have come due (psa.reminders; the owner's own,
  on tickets they can still open; listed on My Work);
* unread contract notifications (contracts.views.dashboard: MSP staff with
  contracts_view; only contracts the user may see);
* the user's own quotes and invoices a customer opened for the first time
  (psa.views.doc_view_notices: PSA on, MSP staff; psa.DocumentViewNotice);
* connected applications that are Security Blocked, Offline or Degraded
  (connect.alerts.bell_count: Connect on, view_app_connections);
* unread agreement over- / under-servicing alerts (reports.agreement_usage,
  Phase 36.3: reports on, MSP staff with reports_view_financial; only
  customers in the user's scope);
* uses of a break-glass account not yet acknowledged (superusers;
  accounts.break_glass) and overdue access reviews (reviewers;
  accounts.access_reviews);
* unread threat intelligence briefings (threat_exposure, 119.19: the
  module, Threat intelligence and Watchlists on, threat_view_intel);
* open threat intelligence alerts (threat_exposure.workflows.alerting,
  119.17: the module, Threat intelligence and Notification rules on; only
  customers where the user holds threat_view_details);
* a newer release found by the scheduled update check (superusers).

Counts are cached per user and customer for a minute, so a page costs one
cache read; the pages themselves always show live data.
"""
import logging

from django.core.cache import cache
from django.urls import NoReverseMatch, reverse
from django.utils import timezone
from django.utils.translation import gettext_lazy as _

logger = logging.getLogger(__name__)

CACHE_SECONDS = 60
# Bound on how many RMM requests are checked one by one for qualification.
RMM_CHECK_LIMIT = 25


def _psa_approvals(user, ctx):
    if not ctx.get('psa_enabled'):
        return None
    from psa.visibility import is_msp_staff
    if not is_msp_staff(user):
        return None
    from psa.models import PSAApproval
    org = _org(ctx)
    qs = PSAApproval.objects.filter(status='pending', is_client_approval=False)
    if org is not None:
        qs = qs.filter(organization=org)
    elif not (user.is_superuser or ctx.get('is_staff_user')):
        return None
    else:
        from psa.visibility import scope_staff_approvals
        qs = scope_staff_approvals(qs, user)
    return qs.count()


def _rmm_approvals(user, ctx):
    from rmm_permissions.decision import is_technician
    if not is_technician(user):
        return None
    from rmm_permissions import approvals as svc
    n = 0
    for a in svc.open_for(user).exclude(requester=user)[:RMM_CHECK_LIMIT]:
        try:
            if not svc.refusal(a, user):
                n += 1
        except Exception:
            continue
    return n


def _secure_notes(user, ctx):
    if not ctx.get('secure_notes_enabled'):
        return None
    from core.models import SecureNote
    return (SecureNote.objects.filter(recipients=user, is_deleted=False)
            .exclude(expires_at__lt=timezone.now())
            .exclude(read_by=user).count())


def _contracts(user, ctx):
    from psa.visibility import is_msp_staff
    from contracts import permissions as perms
    if not (is_msp_staff(user) and perms.has_any(user, perms.VIEW)):
        return None
    from contracts.models import ContractDocument, ContractNotification
    return ContractNotification.objects.filter(
        user=user, read_at__isnull=True,
        contract__in=perms.scope(ContractDocument.objects.all(), user)).count()


def _ticket_reminders(user, ctx):
    from psa.visibility import is_msp_staff
    if not (ctx.get('psa_enabled') and is_msp_staff(user)):
        return None
    request = ctx.get('request')
    if request is None:
        return None
    from psa.reminders import reminders_for
    from psa.views import _scoped_ticket_qs
    return reminders_for(user, _scoped_ticket_qs(request)).filter(fired_at__isnull=False).count()


def _doc_views(user, ctx):
    from psa.visibility import is_msp_staff
    if not (ctx.get('psa_enabled') and is_msp_staff(user)):
        return None
    from psa.models import DocumentViewNotice
    return DocumentViewNotice.objects.filter(user=user, read_at__isnull=True).count()


def _agreement_usage(user, ctx):
    # reports:agreement_reconciliation (MSP staff, reports_view_financial
    # across customers); only listed while there is something unread.
    from psa.visibility import is_msp_staff
    if not is_msp_staff(user):
        return None
    from core.feature_gates import feature_on
    if not feature_on('reports_enabled'):
        return None
    from reports.agreement_usage import unread_count
    return unread_count(user) or None


def _break_glass(user, ctx):
    from accounts.break_glass import bell_count
    return bell_count(user, ctx)


def _access_reviews(user, ctx):
    from accounts.access_reviews import bell_count
    return bell_count(user, ctx)


def _vault_incidents(user, ctx):
    from vault.detection import bell_count
    return bell_count(user, ctx)


def _ti_briefings(user, ctx):
    """119.19: unread threat briefings delivered to the bell (threat_exposure
    watch gate: the module, Threat intelligence, Watchlists and briefings,
    threat_view_intel). None hides the row."""
    from threat_exposure import access
    if not access.intel_feature_enabled('intel_watchlists_enabled') or not access.holds_anywhere(
            user, access.INTEL_VIEW_PERM):
        return None
    from threat_exposure.models import ThreatBriefing
    return ThreatBriefing.objects.filter(user=user, read_at__isnull=True).count()
def _intel_alerts(user, ctx):
    # 119.17: open threat intelligence alerts the user may see (threat_view_details at the customer).
    from threat_exposure.workflows.alerting import bell_count
    return bell_count(user)


def _connected_apps(user, ctx):
    from connect.alerts import bell_count
    return bell_count(user, ctx)


# key, label, icon, url name, counter
SOURCES = (
    ('psa_approvals', _('Approvals waiting for a decision'), 'fa-circle-check', 'psa:approval_list',
     _psa_approvals),
    ('rmm_approvals', _('RMM approval requests'), 'fa-user-lock', 'rmm_permissions:approvals',
     _rmm_approvals),
    ('secure_notes', _('Unread secure notes'), 'fa-lock', 'core:secure_note_inbox', _secure_notes),
    ('ticket_reminders', _('Ticket reminders due'), 'fa-clock', 'psa:my_work', _ticket_reminders),
    ('contracts', _('Contract notifications'), 'fa-file-signature', 'contracts:dashboard', _contracts),
    ('doc_views', _('Quotes and invoices opened by customers'), 'fa-envelope-open-text', 'psa:doc_view_notices',
     _doc_views),
    ('connected_apps', _('Connected applications needing attention'), 'fa-link', 'connect:index',
     _connected_apps),
    ('agreement_usage', _('Agreement over- / under-servicing alerts'), 'fa-scale-unbalanced',
     'reports:agreement_reconciliation', _agreement_usage),
    ('break_glass', _('Break-glass account uses to acknowledge'), 'fa-triangle-exclamation', 'accounts:break_glass',
     _break_glass),
    ('access_reviews', _('Overdue access reviews'), 'fa-user-check', 'accounts:access_review_list',
     _access_reviews),
    ('vault_incidents', _('Open vault security incidents'), 'fa-user-shield', 'vault:security_incidents',
     _vault_incidents),
    ('ti_briefings', _('Unread threat briefings'), 'fa-newspaper', 'threat_exposure:ti_briefings', _ti_briefings),
    ('intel_alerts', _('Threat intelligence alerts to acknowledge'), 'fa-biohazard', 'threat_exposure:ti_alerts',
     _intel_alerts),
)


def _org(ctx):
    request = ctx.get('request')
    org = getattr(request, 'current_organization', None) if request is not None else None
    return org if org is not None else ctx.get('current_organization')


def _counts(user, ctx):
    org = _org(ctx)
    joined = getattr(user, 'date_joined', None)
    # The module switches the sources depend on are part of the key, so
    # turning one off drops its row at once rather than after a minute.
    # So is the authorization generation (accounts.authz_cache): a role,
    # membership or scope change anywhere drops the cached counts at once,
    # instead of showing figures from the old access for up to a minute.
    # The shared generation (database row, read once per request) carries a
    # change made in another worker process; generation() alone is this
    # process's cache (153.80).
    from accounts import authz_cache
    key = 'navnotes:%s:%s:%s:%d%d:g%s:s%s' % (user.pk, joined.timestamp() if joined else '',
                                              getattr(org, 'pk', ''), bool(ctx.get('psa_enabled')),
                                              bool(ctx.get('secure_notes_enabled')),
                                              authz_cache.generation(),
                                              authz_cache.shared_generation(ctx.get('request')))
    counts = cache.get(key)
    if counts is not None:
        return counts
    counts = {}
    for name, _label, _icon, _url, fn in SOURCES:
        try:
            n = fn(user, ctx)
        except Exception:
            logger.exception('notification source %s failed', name)
            n = None
        if n is not None:
            counts[name] = n
    cache.set(key, counts, CACHE_SECONDS)
    return counts


def for_context(ctx):
    """``{'items': [{key, label, icon, href, count}], 'total'}`` for the bell.

    Only sources the user may open are listed (with a zero count when there
    is nothing new), and each link passes the sidebar's URL-prefix probe.
    """
    user = ctx.get('user')
    if user is None or not getattr(user, 'is_authenticated', False):
        return {'items': [], 'total': 0}
    from core.navigation import _PermProbe
    probe = _PermProbe(ctx)
    counts = _counts(user, ctx)
    items = []
    for name, label, icon, url_name, _fn in SOURCES:
        if name not in counts:
            continue
        try:
            href = reverse(url_name)
        except NoReverseMatch:
            continue
        if not probe.allows(href):
            continue
        items.append({'key': name, 'label': label, 'icon': f'fas {icon}', 'href': href,
                      'count': counts[name]})
    # A newer release the scheduled update check found (superusers only, the
    # ones who can apply it; core.context_processors._update_badge).
    badge = ctx.get('update_badge')
    if badge and user.is_superuser:
        try:
            label = (_('Security update available: v%(v)s') if badge.get('security')
                     else _('Update available: v%(v)s')) % {'v': badge['version']}
            items.insert(0, {'key': 'update', 'label': label,
                             'icon': 'fas fa-shield-halved' if badge.get('security') else 'fas fa-circle-arrow-up',
                             'href': reverse('core:system_updates'),
                             'count': 1})
        except NoReverseMatch:
            pass
    return {'items': items, 'total': sum(i['count'] for i in items)}
