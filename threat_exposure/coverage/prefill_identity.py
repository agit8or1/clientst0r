"""Identity and authentication pre-fill (118.7) from records Clientst0r
already holds:

* the Microsoft 365 / Entra data of the last sync (coverage.m365): MFA
  enforcement for all members and for administrators from conditional access
  policies, conditional access, device compliance, sign-in risk and location
  policies, legacy authentication blocking, phishing-resistant strength and
  guest accounts;
* the identity lifecycle records of Phase 111 (accounts.AccessReview): the
  periodic access review of who can reach this customer's records in
  Clientst0r. It is documentation evidence (provenance ``manual``) and says so,
  because it does not review the customer's own directory.

Only what the data shows is proposed. A policy that does not exist in the
sync never proves a control missing (security defaults and per-user MFA are
not synced), so such controls stay unknown.
"""
from __future__ import annotations

from datetime import timedelta

from django.utils import timezone

from . import m365
from .capture import Proposal, scope_kwargs, source_status

ADAPTER = 'identity_local'


def _population(tenant, label, many):
    return f'Microsoft 365 {tenant.name}: {label}'[:80] if many else f'Microsoft 365: {label}'


def proposals(org, now=None):
    """(proposals, source lines) for `org`."""
    now = now or timezone.now()
    out, sources = [], []
    tenants = m365.tenants(org, now)
    many = len(tenants) > 1
    for t in tenants:
        sources.append(source_status(t.source['label'], t.synced_at, connected=t.connected,
                                     stale_after=m365.STALE_AFTER, now=now,
                                     note='' if t.connected else 'inactive or the last sync failed'))
        base = {'observed_at': t.synced_at, 'source_connected': t.connected, 'evidence_source': 'integration',
                'evidence_confidence': 0.7}
        src = [t.source]
        detail = {'application': 'Microsoft 365', 'platform': 'Microsoft Entra ID'}
        cov = m365.mfa_coverage(t)
        if cov['all']:
            num, den, enf, state, note = cov['all']
            out.append(Proposal('identity-mfa-enforcement', dict(base, state=state, coverage_numerator=num,
                                                                 coverage_denominator=den, enforcement=enf),
                                src, note, scope=scope_kwargs('population',
                                                              population=_population(t, 'all users', many)),
                                last_sync_at=t.synced_at, detail=dict(detail, account_type='all members')))
        if cov['admins']:
            num, den, enf, state, note = cov['admins']
            for key in ('identity-administrative-mfa-enforcement', 'cloud-saas-privileged-cloud-accounts-with-mfa'):
                scope = (scope_kwargs('population', population=_population(t, 'administrators', many))
                         if key.startswith('identity') else scope_kwargs())
                out.append(Proposal(key, dict(base, state=state, coverage_numerator=num, coverage_denominator=den,
                                              enforcement=enf), src, note, scope=scope, last_sync_at=t.synced_at,
                                    detail=dict(detail, account_type='administrators')))
        on, rep = m365.enabled(t.policies), m365.report_only(t.policies)
        if t.policies:
            if on:
                out.append(Proposal('identity-conditional-access', dict(base, state='enabled_unverified'), src,
                                    f'{len(on)} enabled and {len(rep)} report-only conditional access policies.',
                                    last_sync_at=t.synced_at))
            elif rep:
                out.append(Proposal('identity-conditional-access', dict(base, state='monitoring_only'), src,
                                    f'Only report-only conditional access policies ({len(rep)}).',
                                    last_sync_at=t.synced_at))
            for key, test, what in (
                    ('identity-device-compliance-required', m365.requires_compliant_device,
                     'requires a compliant or domain-joined device'),
                    ('identity-sign-in-risk-policies', m365.uses_risk, 'uses sign-in or user risk'),
                    ('identity-geographic-access-policies', m365.uses_locations, 'uses named locations'),
                    ('identity-legacy-authentication-blocked', m365.blocks_legacy_auth,
                     'blocks legacy authentication clients'),
                    ('identity-phishing-resistant-authentication', m365.phishing_resistant,
                     'requires a phishing-resistant authentication strength'),
            ):
                hits = [p for p in on if test(p)]
                if hits:
                    names = ', '.join(str(p.get('displayName') or '')[:60] for p in hits[:3])
                    out.append(Proposal(key, dict(base, state='enabled_unverified'), src,
                                        f'{len(hits)} enabled policy(ies) {what}: {names}.',
                                        last_sync_at=t.synced_at))
        if t.users:
            out.append(Proposal('identity-guest-accounts-reviewed', dict(base, state='unknown'), src,
                                f'{len(t.guests)} guest account(s) of {len(t.users)} enabled accounts; the review '
                                'itself is recorded by a technician.', last_sync_at=t.synced_at,
                                detail={'guest_count': len(t.guests), 'account_count': len(t.users)}))
    out.extend(_access_reviews(org, now, sources))
    return out, sources


def _access_reviews(org, now, sources):
    from accounts.identity_models import AccessReview, AccessReviewSchedule
    schedule = AccessReviewSchedule.objects.filter(organization=org).first()
    last = (AccessReview.objects.filter(organization=org, status=AccessReview.STATUS_COMPLETED)
            .order_by('-completed_at').first())
    if last is None or last.completed_at is None:
        return []
    interval = (schedule.interval_days + schedule.due_days) if schedule else 90 + 14
    sources.append(source_status('Access reviews (Phase 111)', last.completed_at, connected=True,
                                 stale_after=timedelta(days=interval), now=now))
    return [Proposal(
        'identity-periodic-access-reviews',
        {'state': 'partially_implemented', 'observed_at': last.completed_at, 'freshness_limit_days': interval,
         'evidence_source': 'document', 'evidence_confidence': 0.6},
        [{'type': 'accounts.AccessReview', 'id': last.pk, 'label': f'Access review {last.pk}'}],
        f'Access review completed {last.completed_at:%Y-%m-%d} ({last.kept_count} kept, {last.revoked_count} '
        'revoked). It covers access to this customer\'s records in Clientst0r, not the customer\'s own directory.',
        provenance='manual', observation_source='clientst0r_record')]
