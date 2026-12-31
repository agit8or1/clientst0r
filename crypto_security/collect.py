"""Evidence from records Clientst0r already holds (158).

    run_due(now)              every approved authorization whose interval has passed
    collect(authorization)    one of them

Nothing is contacted: these are records of the website monitor, the documented
VPNs and backup plans, and what device management and RMM connections reported.
`ingest.store` checks the authorization for every fact.

What a record doesn't name is stored as "Not recorded", which counts as
unknown. What people wrote down is a statement, not an observation.
"""
from __future__ import annotations

import logging
import re
from datetime import timedelta

from django.db.models import F, Q
from django.utils import timezone

from . import capability, switches
from .engine.taxonomy import normalize
from .ingest import Fact, fingerprint, store
from .models import CollectionAuthorization, CryptoRecord

log = logging.getLogger('crypto_security.collect')
NOT_RECORDED, NONE = 'Not recorded', 'No encryption'
KEX, SIG, BULK, REST = 'key_establishment', 'signature', 'bulk_encryption', 'storage_encryption'
PER_RUN, MAX_FACTS = 5, 20000
RETRY = timedelta(hours=1)


# --- Clientst0r's own records ------------------------------------------------------

_CIPHERS = ((re.compile(r'AES_?-?256[_-]GCM'), 'AES-256-GCM'), (re.compile(r'AES_?-?128[_-]GCM'), 'AES-128-GCM'),
            (re.compile(r'CHACHA20'), 'ChaCha20-Poly1305'))


def _cipher(name):
    return next((label for pattern, label in _CIPHERS if pattern.search(name.upper())), name)


def _certificates(org):
    """What the last successful check of a website saw."""
    from monitoring.models import WebsiteMonitor
    rows = WebsiteMonitor.objects.filter(organization=org, is_enabled=True, ssl_enabled=True).exclude(
        ssl_key='').exclude(last_checked_at=None).exclude(last_error__contains='Certificate details unavailable').exclude(status='down')
    for row in rows.iterator():
        shared = {'category': 'web_hosting', 'state': 'observed', 'confidence': 'high', 'protocol': 'TLS',
                  'source_record': f'monitor:{row.pk}', 'observed_at': row.last_checked_at}
        yield Fact(algorithm=row.ssl_key, purpose=SIG, component=f'{row.name}: certificate key', **shared)
        if row.ssl_signature:
            yield Fact(algorithm=row.ssl_signature, purpose='certificate', component=f'{row.name}: signature of the issuer', **shared)
        if row.ssl_cipher:
            yield Fact(algorithm=_cipher(row.ssl_cipher), purpose=BULK, component=f'{row.name}: connection', **shared)


def _vpns(org):
    """WireGuard has no choice of algorithms. For everything else the documentation names none."""
    from customer360.models import VPNConnection
    for row in VPNConnection.objects.filter(organization=org).select_related('gateway_asset').iterator():
        asset = row.gateway_asset if row.gateway_asset and row.gateway_asset.organization_id == org.pk else None
        shared = {'category': 'vpn', 'state': 'manual_attested', 'confidence': 'medium', 'asset': asset, 'component': row.name,
                  'protocol': row.protocol, 'source_record': f'vpn:{row.pk}', 'observed_at': row.updated_at}
        if 'wireguard' in row.protocol.lower():
            yield Fact(algorithm='X25519', purpose=KEX, **shared)
            yield Fact(algorithm='ChaCha20-Poly1305', purpose=BULK, **shared)
        else:
            yield Fact(algorithm=NOT_RECORDED, purpose=KEX, **shared)


def _backups(org):
    from customer360.models import BackupPlan
    for row in BackupPlan.objects.filter(organization=org, is_active=True).exclude(encrypted=None).iterator():
        yield Fact(category='backup', algorithm=NOT_RECORDED if row.encrypted else NONE, purpose=REST, state='manual_attested',
                   confidence='medium', component=row.name, source_record=f'backup:{row.pk}', observed_at=row.updated_at)


def _own(org):
    for part in (_certificates, _vpns, _backups):
        yield from part(org)


# --- what integrations reported ----------------------------------------------------

def _able(found, component, version, **shared):
    for algorithm, purpose in found.uses:
        yield Fact(algorithm=algorithm, purpose=purpose, state='supported', confidence='medium', component=component,
                   component_version=version[:100], vendor=found.product if found.product != 'Windows' else 'Microsoft', **shared)


def _devices(org):
    """Device management: is storage encrypted, and what can the system do?"""
    from mdm.models import MdmDevice
    for row in MdmDevice.objects.filter(organization=org, removed_at=None).select_related('asset').iterator():
        asset = row.asset if row.asset and row.asset.organization_id == org.pk else None
        prefix = '' if asset else f'{row.name or row.provider_id}: '
        shared = {'category': 'endpoints', 'asset': asset, 'source_record': f'device:{row.pk}', 'observed_at': row.observed_at}
        if row.encrypted is not None:
            yield Fact(algorithm=NOT_RECORDED if row.encrypted else NONE, purpose=REST, state='enabled', confidence='high',
                       component=f'{prefix}device storage', **shared)
        found = capability.of_system(row.platform, f'{row.os_name} {row.os_version}')
        if found:
            yield from _able(found, f'{prefix}{row.get_platform_display()}', row.os_version, **shared)


def _managed(org):
    """RMM: what the operating system and installed libraries can do."""
    from integrations.models import RMMDevice, RMMSoftware

    def owner(device):
        asset = device.linked_asset if device.linked_asset and device.linked_asset.organization_id == org.pk else None
        return asset, '' if asset else f'{device.device_name}: '
    for row in RMMDevice.objects.filter(organization=org).exclude(os_type='').select_related('linked_asset').iterator():
        found = capability.of_system(row.os_type, row.os_version)
        if found:
            asset, prefix = owner(row)
            yield from _able(found, f'{prefix}{row.get_os_type_display()}', row.os_version, asset=asset, category='endpoints',
                             source_record=f'rmm:{row.pk}', observed_at=row.last_seen or row.updated_at)
    named = Q(name__istartswith='openssl') | Q(name__istartswith='openssh') | Q(name__istartswith='libopenss')
    for row in RMMSoftware.objects.filter(named, organization=org).select_related('device__linked_asset').iterator():
        found = capability.of_software(row.name, row.version)
        if found:
            asset, prefix = owner(row.device)
            yield from _able(found, f'{prefix}{row.name}', row.version, asset=asset, category='software',
                             source_record=f'software:{row.device_id}:{row.name}'[:200], observed_at=row.last_synced_at)


READERS = {'clientst0r': _own, 'mdm': _devices, 'rmm': _managed}


# --- running -----------------------------------------------------------------------

def _facts(org, source):
    """At most MAX_FACTS, so one customer can't hold up the others."""
    for number, fact in enumerate(READERS[source](org)):
        if number >= MAX_FACTS:
            log.warning('Customer %s has more than %s %s records; the rest was left out', org.pk, MAX_FACTS, source)
            return
        yield fact


def _replaced(org, source, facts, now):
    """A record that now says something else: the old use is over. A record that vanished proves nothing."""
    said, spoke = set(), set()
    for fact in facts:
        said.add(fingerprint(fact, normalize(fact.algorithm)))
        # Per device and part of it: silence about the storage is no news about the storage.
        spoke.add((fact.source_record, fact.component))
    rows = CryptoRecord.objects.filter(organization=org, retired_at=None, current__source=source).exclude(
        current__state='removed').select_related('asset', 'current')
    for row in rows.iterator():
        if row.fingerprint not in said and (row.current.source_record, row.component) in spoke:
            yield Fact(category=row.category, algorithm=row.algorithm_name, purpose=row.purpose, state='removed',
                       confidence=row.current.confidence, asset=row.asset, component=row.component, protocol=row.protocol,
                       protocol_version=row.protocol_version, source_record=row.current.source_record, observed_at=now)


def collect(authorization, now=None):
    """(outcome, note) of one approved authorization."""
    now, org, source = now or timezone.now(), authorization.organization, authorization.source
    facts = list(_facts(org, source))
    out = store(org, facts, source=source, now=now)
    over = list(_replaced(org, source, facts, now))
    if over:
        store(org, over, source=source, now=now)
    refused = sum(out.refused.values())
    note = f'New: {out.created}, changed: {out.updated}, the same: {out.unchanged}, replaced: {len(over)}'
    return out, note + (f', outside the authorizations: {refused}' if refused else '')


def next_time(row):
    return row.collected_at + timedelta(minutes=row.min_interval_minutes) if row.collected_at else None


def run_one(row, now=None):
    """'' when it isn't its time yet, or another run has it. Claimed first, so two schedulers never do the same."""
    now = now or timezone.now()
    due = next_time(row)
    if row.source not in READERS or (due and due > now):
        return ''
    if not CollectionAuthorization.objects.filter(pk=row.pk, status=CollectionAuthorization.APPROVED,
                                                  collected_at=row.collected_at).update(collected_at=now):
        return ''
    try:
        _out, note = collect(row, now)
    except Exception:
        # Tried again in an hour, not every minute.
        CollectionAuthorization.objects.filter(pk=row.pk).update(
            collected_at=min(now, now - timedelta(minutes=row.min_interval_minutes) + RETRY), collected_note='The last collection failed.')
        raise
    CollectionAuthorization.objects.filter(pk=row.pk).update(collected_note=note[:300])
    return note


def due(now):
    rows = CollectionAuthorization.objects.filter(
        status=CollectionAuthorization.APPROVED, source__in=READERS, effective_from__lte=now, expires_at__gt=now,
        organization__is_active=True).select_related('organization').order_by(F('collected_at').asc(nulls_first=True), 'pk')
    return [row for row in rows if (next_time(row) or now) <= now and switches.scope_enabled(row.organization_id)]


def run_due(now=None):
    if not switches.feature_enabled('collection_enabled'):
        return 0
    now, done = now or timezone.now(), 0
    for row in due(now)[:PER_RUN]:
        try:
            done += bool(run_one(row, now))
        except Exception:
            log.exception('Collecting for authorization %s failed', row.pk)
    return done
