"""Cloud, SaaS and data protection pre-fill (118.11) from records Clientst0r
already holds, and Microsoft Secure Score.

* Microsoft 365 sync data (coverage.m365): privileged cloud accounts with MFA
  (from conditional access, see coverage.m365.mfa_coverage), Defender alerts
  collected, guest and administrator counts;
* documentation: ``customer360.CloudService`` (the SaaS application
  inventory) and the 118.4 data classification records.

**Microsoft Secure Score** is copied into ``SecureScoreRecord`` and shown on
its own. It is Microsoft's percentage of configured Microsoft controls
(higher is better); the Threat & Exposure risk score runs the other way and
is computed only by the engine. Secure Score never fills a control answer
and never substitutes for the risk score.
"""
from __future__ import annotations

from django.db import transaction
from django.utils import timezone
from django.utils.dateparse import parse_datetime

from . import m365
from .capture import Proposal, source_status

ADAPTER = 'cloud_local'


def sync_secure_scores(org, now=None):
    """Store the Secure Score each Microsoft 365 connection's last sync holds
    (one row per connection and score date). Returns the rows written or
    updated."""
    from ..models import SecureScoreRecord
    now = now or timezone.now()
    written = []
    with transaction.atomic():
        for t in m365.tenants(org, now):
            s = t.secure_score
            if not s:
                continue
            try:
                current = float(s.get('currentScore'))
            except (TypeError, ValueError):
                continue
            try:
                maximum = float(s.get('maxScore')) if s.get('maxScore') is not None else None
            except (TypeError, ValueError):
                maximum = None
            pct = s.get('percentageScore')
            try:
                pct = float(pct) if pct is not None else (round(current / maximum * 100, 1) if maximum else None)
            except (TypeError, ValueError):
                pct = None
            dt = parse_datetime(str(s.get('createdDateTime') or ''))
            score_date = dt.date() if dt else None
            row, _created = SecureScoreRecord.objects.update_or_create(
                organization=org, connection=t.connection, score_date=score_date,
                defaults={'connection_name': t.name[:255], 'current_score': current, 'max_score': maximum,
                          'percentage': pct, 'synced_at': t.synced_at, 'source_connected': t.connected})
            written.append(row)
    return written


def latest_secure_scores(org):
    """The newest SecureScoreRecord per connection."""
    from ..models import SecureScoreRecord
    seen, out = set(), []
    for r in SecureScoreRecord.objects.filter(organization=org).order_by('-score_date', '-pk')[:50]:
        if r.connection_id in seen:
            continue
        seen.add(r.connection_id)
        out.append(r)
    return out


def proposals(org, now=None):
    from customer360.models import CloudService

    from ..models import DataClassificationRecord
    now = now or timezone.now()
    out, sources = [], []
    for t in m365.tenants(org, now):
        sources.append(source_status(t.source['label'], t.synced_at, connected=t.connected,
                                     stale_after=m365.STALE_AFTER, now=now))
        base = {'observed_at': t.synced_at, 'source_connected': t.connected, 'evidence_source': 'integration',
                'evidence_confidence': 0.7}
        if t.defender_alerts:
            out.append(Proposal('cloud-saas-cloud-security-alerts', dict(base, state='enabled_unverified'),
                                [t.source], f'The sync collects Microsoft Defender alerts ({len(t.defender_alerts)} '
                                'in the last sync).', last_sync_at=t.synced_at))
        if t.users:
            out.append(Proposal('cloud-saas-guest-accounts-reviewed-cloud', dict(base, state='unknown'), [t.source],
                                f'{len(t.guests)} guest account(s) in the tenant; the review is recorded by a '
                                'technician.', last_sync_at=t.synced_at, detail={'guest_count': len(t.guests)}))
        if t.roles:
            out.append(Proposal('cloud-saas-administrative-roles-reviewed', dict(base, state='unknown'), [t.source],
                                f'{len(t.admins)} account(s) hold an administrator role across {len(t.roles)} '
                                'active directory roles; the review is recorded by a technician.',
                                last_sync_at=t.synced_at, detail={'admin_count': len(t.admins)}))
    apps = list(CloudService.objects.filter(organization=org, archived=False).only('id', 'name', 'updated_at')[:200])
    if apps:
        out.append(Proposal('cloud-saas-saas-application-inventory',
                            {'state': 'enabled_unverified', 'observed_at': max(a.updated_at for a in apps),
                             'evidence_source': 'document', 'evidence_confidence': 0.6},
                            [{'type': 'customer360.CloudService', 'id': a.pk, 'label': a.name} for a in apps][:10],
                            f'{len(apps)} cloud services and SaaS applications are documented in Customer 360.',
                            provenance='manual', observation_source='clientst0r_record',
                            detail={'application_count': len(apps)}))
    classes = list(DataClassificationRecord.objects.filter(organization=org, present__isnull=False)
                   .only('id', 'classification', 'updated_at')[:50])
    if classes:
        out.append(Proposal('data-protection-data-classification-documented',
                            {'state': 'enabled_unverified', 'observed_at': max(c.updated_at for c in classes),
                             'evidence_source': 'document', 'evidence_confidence': 0.6},
                            [{'type': 'threat_exposure.DataClassificationRecord', 'id': c.pk,
                              'label': c.get_classification_display()} for c in classes][:10],
                            f'{len(classes)} data classes are answered in the business risk profile.',
                            provenance='manual', observation_source='clientst0r_record'))
    return out, sources


def sources(org, now=None):
    now = now or timezone.now()
    return [source_status(t.source['label'], t.synced_at, connected=t.connected, stale_after=m365.STALE_AFTER,
                          now=now) for t in m365.tenants(org, now)]
