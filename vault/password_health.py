"""Password health for the Vault Security dashboard (roadmap 151.20).

Without reading any secret (aggregate queries on stored metadata):
  weak         strength score stored when the password was saved below 50
  expired      expires_at in the past
  stale        not changed for STALE_DAYS (updated_at)
  compromised  the latest breach check of the entry found it in a breach
High-security (host-proof) entries cannot be judged by the server: they are
counted separately as unknown, never as healthy.

Reuse needs the passwords themselves, so it is never computed on a page view.
An administrator starts a reuse check (run_reuse_check): it goes through the
server-use policy (vault.server_use: lockdowns, classifications that forbid
server use, host-proof entries are refused and counted; one durable audit row
before anything is decrypted), decrypts each entry in memory, keeps only an
HMAC-SHA256 of it under a random key generated for this check and dropped when
it returns, and stores per customer the counts and the groups of entry ids that
share a password (VaultPasswordHealthCheck). No password, hash or digest is
stored, logged, cached or returned.
"""
from __future__ import annotations

import hashlib
import hmac
import logging
import secrets
from datetime import timedelta

from django.db.models import Count, OuterRef, Q, Subquery
from django.utils import timezone

logger = logging.getLogger('vault')

WEAK_BELOW = 50
STALE_DAYS = 365
REUSE_MAX_AGE = timedelta(days=30)
MAX_GROUPS_PER_CUSTOMER = 200
LIST_LIMIT = 200

LISTS = {
    'weak': 'Weak passwords',
    'expired': 'Expired passwords',
    'stale': f'Not changed for {STALE_DAYS} days',
    'compromised': 'Found in a breach',
    'reused': 'Reused within the customer',
    'legacy': 'Legacy encryption format',
    'host_proof': 'High-security (not checked by the server)',
}


def _entries(scope_orgs, classification=''):
    from .models import Password
    qs = Password.objects.filter(is_personal=False)
    if scope_orgs is not None:
        qs = qs.filter(organization_id__in=scope_orgs)
    if classification:
        qs = qs.filter(classification=classification)
    return qs


def _latest_breach():
    from .models import PasswordBreachCheck
    return Subquery(PasswordBreachCheck.objects.filter(password=OuterRef('pk')).order_by('-checked_at')
                    .values('is_breached')[:1])


def _filters(now):
    server = ~Q(protection='host_proof')
    with_pw = server & ~Q(encrypted_password='')
    return {
        'weak': with_pw & Q(strength_score__lt=WEAK_BELOW),
        'expired': server & Q(expires_at__lt=now),
        'stale': with_pw & Q(updated_at__lt=now - timedelta(days=STALE_DAYS)),
        'host_proof': Q(protection='host_proof'),
    }


def health_counts(scope_orgs, classification=''):
    """Counts for the dashboard (one aggregate query plus one for breaches)."""
    now = timezone.now()
    qs = _entries(scope_orgs, classification)
    f = _filters(now)
    agg = qs.aggregate(
        total=Count('pk'),
        with_password=Count('pk', filter=~Q(protection='host_proof') & ~Q(encrypted_password='')),
        weak=Count('pk', filter=f['weak']), expired=Count('pk', filter=f['expired']),
        stale=Count('pk', filter=f['stale']), host_proof=Count('pk', filter=f['host_proof']),
    )
    breached = qs.filter(~Q(protection='host_proof')).annotate(_breached=_latest_breach()) \
        .aggregate(checked=Count('pk', filter=Q(_breached__isnull=False)),
                   compromised=Count('pk', filter=Q(_breached=True)))
    agg.update(breach_checked=breached['checked'], compromised=breached['compromised'])
    agg['reuse'] = reuse_summary(scope_orgs, classification)
    return agg


def list_entries(kind, scope_orgs, classification='', limit=LIST_LIMIT):
    """Drill-down: (rows, total) of entries for one list (ids, titles,
    customers, classification, dates; never a value)."""
    if kind not in LISTS:
        return [], 0
    qs = _entries(scope_orgs, classification)
    now = timezone.now()
    if kind == 'compromised':
        qs = qs.filter(~Q(protection='host_proof')).annotate(_breached=_latest_breach()).filter(_breached=True)
    elif kind == 'reused':
        ids = set()
        for group in reuse_groups(scope_orgs):
            ids.update(group)
        qs = qs.filter(pk__in=ids)
    elif kind == 'legacy':
        from vault.crypto import CRYPTO_VERSION_ENVELOPE
        qs = qs.filter(crypto_version__lt=CRYPTO_VERSION_ENVELOPE)
    else:
        qs = qs.filter(_filters(now)[kind])
    total = qs.count()
    rows = list(qs.select_related('organization').order_by('organization__name', 'title')
                .only('pk', 'title', 'organization__name', 'classification', 'updated_at', 'expires_at',
                      'strength_score')[:limit])
    return rows, total


# --- reuse --------------------------------------------------------------------------------

def _latest_checks(limit=50):
    from .models_health import VaultPasswordHealthCheck
    return list(VaultPasswordHealthCheck.objects.order_by('-at', '-id')[:limit])


def _per_customer(scope_orgs):
    """{org id: (check, result)} from the newest check covering each customer
    within REUSE_MAX_AGE."""
    out = {}
    cutoff = timezone.now() - REUSE_MAX_AGE
    for check in _latest_checks():
        if check.at < cutoff:
            break
        for key, result in (check.results or {}).items():
            try:
                org_id = int(key)
            except (TypeError, ValueError):
                continue
            if scope_orgs is not None and org_id not in scope_orgs:
                continue
            out.setdefault(org_id, (check, result))
    return out


def reuse_summary(scope_orgs, classification=''):
    """{'state': 'unknown'|'known', 'checked', 'reused', 'groups', 'checked_at', 'customers_unchecked'}.
    Unknown when no check of the last 30 days covers every customer in scope
    (customers without entries need none). The classification filter does not
    apply (reuse is compared across the whole customer)."""
    orgs_with_entries = set(_entries(scope_orgs).exclude(protection='host_proof').exclude(encrypted_password='')
                            .values_list('organization_id', flat=True).distinct())
    per = _per_customer(scope_orgs)
    unchecked = orgs_with_entries - set(per)
    checked = sum(int(r.get('checked', 0)) for _c, r in per.values())
    reused = sum(int(r.get('reused', 0)) for _c, r in per.values())
    groups = sum(len(r.get('groups') or []) for _c, r in per.values())
    oldest = min((c.at for c, _r in per.values()), default=None)
    return {'state': 'unknown' if (unchecked or not per) and orgs_with_entries else 'known',
            'checked': checked, 'reused': reused, 'groups': groups, 'checked_at': oldest,
            'customers_unchecked': len(unchecked)}


def reuse_groups(scope_orgs):
    groups = []
    for _org, (_check, result) in sorted(_per_customer(scope_orgs).items()):
        groups.extend(result.get('groups') or [])
    return groups


def _reuse_results(checked, buckets):
    """Per customer: entries checked, entries sharing a password, and the groups (entry ids only)."""
    results = {}
    for org, n in checked.items():
        results[str(org)] = {'checked': n, 'reused': 0, 'groups': []}
    for (org, _digest), ids in buckets.items():
        if len(ids) > 1:
            r = results[str(org)]
            r['reused'] += len(ids)
            if len(r['groups']) < MAX_GROUPS_PER_CUSTOMER:
                r['groups'].append(sorted(ids))
    return results


def _refused_counts(use):
    refused = {code: len(ids) for code, ids in use.refused.items()}
    for code, ids in use.refused_later.items():
        refused[code] = refused.get(code, 0) + len(ids)
    return refused


def run_reuse_check(*, user, scope_orgs, request=None):
    """Compare the passwords of every server-readable entry in scope, per
    customer. Returns the VaultPasswordHealthCheck. Raises
    vault.server_use.ServerUseAuditError when the audit row cannot be written
    (nothing is decrypted then)."""
    from .models_health import VaultPasswordHealthCheck
    from .server_use import ServerUse, ServerUseRefused
    candidates = list(_entries(scope_orgs).exclude(encrypted_password='').order_by('organization_id', 'pk'))
    use = ServerUse('password_reuse_check', description='Password reuse check (Vault Security dashboard)',
                    actor=user, extra={'scope': 'install' if scope_orgs is None else sorted(scope_orgs)})
    allowed = use.screen(candidates)
    use.begin()
    key = secrets.token_bytes(32)
    buckets = {}
    checked = {}
    unreadable = 0
    try:
        for entry in allowed:
            try:
                plaintext = use.read(entry, entry.get_password)
            except ServerUseRefused:
                continue
            except Exception as exc:  # noqa: BLE001 - counted, never shown with a value
                unreadable += 1
                logger.warning('Password reuse check: entry %s unreadable (%s)', entry.pk, type(exc).__name__)
                continue
            if not plaintext:
                continue
            digest = hmac.new(key, plaintext.encode('utf-8'), hashlib.sha256).digest()
            plaintext = None
            org = entry.organization_id
            checked[org] = checked.get(org, 0) + 1
            buckets.setdefault((org, digest), []).append(entry.pk)
    finally:
        key = None
    results = _reuse_results(checked, buckets)
    buckets.clear()
    refused = _refused_counts(use)
    covered = sorted({e.organization_id for e in candidates} | set(checked))
    return VaultPasswordHealthCheck.objects.create(
        by=user if getattr(user, 'pk', None) else None, install_wide=scope_orgs is None,
        organization_ids=covered, results=results, refused=refused, unreadable=unreadable)
