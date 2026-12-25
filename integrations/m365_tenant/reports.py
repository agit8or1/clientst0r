"""109.2 Tenant reports per customer: users and guests, dormant and disabled
accounts, licence utilisation (licensing records), group membership, MFA
registration, Conditional Access, Secure Score and drift, service health.

Every section carries its freshness: the time of the last good read and
whether it is stale (older than STALE_HOURS) or not available, so stale data
is never shown as current.
"""
from __future__ import annotations

from datetime import timedelta

from django.utils import timezone
from django.utils.dateparse import parse_datetime

from . import fetch

STALE_HOURS = 48
MAX_ROWS = 1000

TABS = [('users', 'Users & guests'), ('dormant', 'Dormant & disabled'), ('licences', 'Licences'),
        ('groups', 'Groups'), ('mfa', 'MFA registration'), ('security', 'Conditional Access & Secure Score'),
        ('health', 'Service health'), ('changes', 'Change log')]
TAB_SECTIONS = {'users': ('users',), 'dormant': ('users', 'sign_in'), 'licences': ('licences',),
                'groups': ('groups', 'members'), 'mfa': ('mfa',),
                'security': ('ca_policies', 'security_defaults', 'secure_score'), 'health': ('service_health',),
                'changes': ()}


def latest_snapshot(conn):
    from integrations.models import M365TenantSnapshot
    return M365TenantSnapshot.objects.filter(connection=conn).order_by('-taken_at', '-pk').first()


def freshness(snapshot, key, now=None):
    """{'label', 'state', 'detail', 'read_at', 'stale'} for one section."""
    now = now or timezone.now()
    label = fetch.PERMISSIONS.get(key, (key, ''))[0]
    if snapshot is None:
        return {'label': label, 'state': 'never', 'detail': 'Never read.', 'read_at': None, 'stale': True}
    s = snapshot.section(key)
    read_at = parse_datetime(s['read_at']) if isinstance(s.get('read_at'), str) else None
    stale = read_at is None or read_at < now - timedelta(hours=STALE_HOURS)
    return {'label': label, 'state': s.get('state') or 'never', 'detail': s.get('detail') or '',
            'read_at': read_at, 'stale': stale}


def _users(conn):
    from integrations.models import M365TenantUser
    return M365TenantUser.objects.filter(connection=conn, organization_id=conn.organization_id,
                                         removed_at__isnull=True)


def users_report(conn, guests_only=False):
    qs = _users(conn)
    if guests_only:
        qs = qs.filter(user_type__iexact='guest')
    return list(qs.order_by('user_type', 'display_name')[:MAX_ROWS])


def dormant_report(conn, now=None):
    """(dormant, never signed in, disabled). Dormant and never-signed-in are
    only computed from users whose sign-in was known on their last read."""
    now = now or timezone.now()
    cutoff = now - timedelta(days=conn.dormant_days or 90)
    enabled = _users(conn).filter(account_enabled=True, sign_in_known=True)
    dormant = list(enabled.filter(last_sign_in_at__lt=cutoff).order_by('last_sign_in_at')[:MAX_ROWS])
    never = list(enabled.filter(last_sign_in_at__isnull=True,
                                created_in_tenant_at__lt=cutoff).order_by('display_name')[:MAX_ROWS])
    disabled = list(_users(conn).filter(account_enabled=False).order_by('display_name')[:MAX_ROWS])
    return dormant, never, disabled


def licence_report(conn):
    """Licence utilisation from the licensing records (source=m365)."""
    from licensing.models import LicenseSubscription
    rows = []
    for sub in (LicenseSubscription.objects.filter(organization_id=conn.organization_id, source='m365')
                .select_related('product').order_by('product__name')):
        bought, used = sub.quantity_purchased or 0, sub.vendor_consumed or 0
        rows.append({'sub': sub, 'sku_id': sub.vendor_subscription_id, 'bought': bought, 'used': used,
                     'free': max(bought - used, 0), 'pct': round(100 * used / bought) if bought else None})
    return rows


def groups_report(conn):
    from integrations.models import M365TenantGroup
    return list(M365TenantGroup.objects.filter(connection=conn, organization_id=conn.organization_id,
                                               removed_at__isnull=True)
                .prefetch_related('memberships').order_by('display_name')[:MAX_ROWS])


def mfa_report(conn):
    qs = _users(conn).filter(account_enabled=True).exclude(user_type__iexact='guest')
    return {'registered': qs.filter(mfa_registered=True).count(),
            'not_registered': list(qs.filter(mfa_registered=False).order_by('display_name')[:MAX_ROWS]),
            'unknown': qs.filter(mfa_registered__isnull=True).count()}


def _security(snapshot):
    return ((snapshot.security if snapshot is not None else {}) or {}).copy()


def _score_delta(score, prev_score):
    if score.get('current') is None or prev_score.get('current') is None:
        return None
    return round(float(score['current']) - float(prev_score['current']), 2)


def security_report(conn, snapshot):
    """Current posture and the drift against the previous snapshot."""
    from integrations.models import M365TenantChange, M365TenantSnapshot
    sec = _security(snapshot)
    if snapshot is None:
        previous, drift = None, []
    else:
        previous = (M365TenantSnapshot.objects.filter(connection=conn, taken_at__lt=snapshot.taken_at)
                    .order_by('-taken_at', '-pk').first())
        drift = list(M365TenantChange.objects.filter(
            snapshot=snapshot, kind__in=('ca_policy', 'security_defaults', 'secure_score')))
    score = sec.get('secure_score') or {}
    delta = _score_delta(score, _security(previous).get('secure_score') or {})
    return {'ca_policies': sec.get('ca_policies') or [], 'security_defaults': sec.get('security_defaults'),
            'secure_score': score, 'score_delta': delta, 'previous': previous, 'drift': drift,
            'stale_keys': sec.get('stale') or []}


def _dicts(values):
    return [v for v in values or [] if isinstance(v, dict)]


def health_report(snapshot):
    data = (snapshot.service_health if snapshot is not None else {}) or {}
    overviews = _dicts(data.get('overviews'))
    degraded = [o for o in overviews if o.get('status') != 'serviceOperational']
    return {'issues': _dicts(data.get('issues')), 'degraded': degraded, 'services': len(overviews)}


def changes_report(conn, limit=300):
    from integrations.models import M365TenantChange
    return list(M365TenantChange.objects.filter(connection=conn, organization_id=conn.organization_id)
                .order_by('-at', '-pk')[:limit])


def tab_context(conn, tab, snapshot):
    builders = {
        'users': lambda: {'users': users_report(conn)},
        'dormant': lambda: dict(zip(('dormant', 'never', 'disabled'), dormant_report(conn))),
        'licences': lambda: {'licences': licence_report(conn)},
        'groups': lambda: {'groups': groups_report(conn)},
        'mfa': lambda: {'mfa': mfa_report(conn)},
        'security': lambda: {'security': security_report(conn, snapshot)},
        'health': lambda: {'health': health_report(snapshot)},
        'changes': lambda: {'changes': changes_report(conn)},
    }
    return builders.get(tab, builders['users'])()
