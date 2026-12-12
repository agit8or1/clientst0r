"""Endpoint and server security pre-fill (118.8) from records Clientst0r
already holds. Nothing here calls an RMM, MDM or security console.

Sources (all optional; a standalone install has none of them):

* ``integrations.RMMDevice``: last agent check-in (``last_seen``), when the
  RMM last returned the device, operating system, and through the per-provider
  field maps of ``integrations.rmm_fields`` the patch facts (pending restart,
  pending patches, last install, Datto RMM's patch status) and Datto RMM's
  ``antivirus`` block, the only stored RMM payload with antivirus state;
* ``assets.Asset``: endpoint inventory, operating system and vendor end of
  support;
* ``mdm.MdmDevice``: management enrollment, compliance and encryption;
* Entra devices of the Microsoft 365 sync (``isCompliant``);
* ``integrations.RMMSoftware`` against ``assets.SoftwarePolicy`` (deny rules,
  and require rules as the approved list for remote support tools);
* ``security_alerts.SecurityAlert``: open high and critical detections.

Per product and endpoint the ten-step ladder is stored in
``EndpointProtectionState``. The steps a sync can observe are *installed*,
*running*, *reporting* and *updated*; *purchased*, *licensed*, *configured*,
*enforced*, *verified effective* and *alert delivery validated* are
technician-set and survive a refresh. A server whose definitions are out of
date, whose updates failed or stalled, whose agent is silent or whose product
is not running becomes a **finding candidate** (an observation with
``raw_payload.finding_candidate = true``) even when the product is installed;
118.17 turns candidates into findings. Data from a disconnected or stale
source never marks anything healthy and never raises a candidate: unknown is
not a failure.
"""
from __future__ import annotations

import math
import re
from collections import defaultdict
from datetime import timedelta

from django.db import transaction
from django.db.models import Q
from django.utils import timezone

from .. import audit
from .capture import Proposal, coverage_state, scope_kwargs, source_status

ADAPTER = 'endpoint_local'
CANDIDATE_ADAPTER = 'endpoint_candidates'
DEVICE_LIMIT = 2000
ENDPOINT_ASSET_TYPES = ('desktop', 'laptop', 'workstation', 'server', 'thin_client', 'tablet', 'mobile')
WORKSTATION_ASSET_TYPES = tuple(t for t in ENDPOINT_ASSET_TYPES if t != 'server')
RMM_STALE = timedelta(days=7)
HEALTHY = ('installed', 'running', 'reporting', 'updated')
OBSERVABLE = frozenset(HEALTHY)

# Operating systems whose vendor support has ended for every edition (a
# conservative list: Windows 10 is left out because extended security updates
# are still sold). An asset's own "vendor end of support" date takes precedence.
UNSUPPORTED_OS = tuple(re.compile(p) for p in (
    r'windows\s*xp', r'windows\s*vista', r'windows\s*7\b', r'windows\s*8(\.1)?\b', r'server\s*2003',
    r'server\s*2008', r'server\s*2012', r'centos(\s*linux)?\s*[5-8]\b', r'ubuntu\s*1[0-6]\.', r'mac\s*os\s*x',
    r'macos\s*(10\.|11\b|12\b)',
))
EDR_PRODUCTS = ('defender for endpoint', 'sentinelone', 'crowdstrike', 'falcon', 'intercept x', 'cortex xdr',
                'carbon black', 'gravityzone', 'huntress', 'eset inspect', 'apex one', 'cylance', 'withsecure',
                'malwarebytes edr', 'sophos mdr', 'cybereason', 'blackpoint')
REMOTE_TOOLS = ('anydesk', 'teamviewer', 'screenconnect', 'connectwise control', 'splashtop', 'logmein', 'rustdesk',
                'ultravnc', 'tightvnc', 'realvnc', 'vnc server', 'gotoassist', 'goto resolve', 'bomgar',
                'beyondtrust remote', 'dameware', 'chrome remote desktop', 'supremo', 'ammyy', 'remotepc',
                'zoho assist')
SEVERITY_UP = {'low': 'medium', 'medium': 'high', 'high': 'critical', 'critical': 'critical'}
CANDIDATE_CONTROL = {
    'agent_silent': 'endpoint-agent-communication-current',
    'product_not_running': 'endpoint-security-agent-operational',
    'definitions_out_of_date': 'endpoint-security-intelligence-up-to-date',
    'engine_out_of_date': 'endpoint-security-engine-up-to-date',
    'failed_updates': 'endpoint-no-failed-updates',
    'stalled_updates': 'endpoint-no-stalled-updates',
}
REASON_LABELS = {
    'agent_silent': 'security agent has not checked in within the freshness threshold',
    'product_not_running': 'security product installed but not running',
    'definitions_out_of_date': 'security intelligence (definitions) out of date',
    'engine_out_of_date': 'security engine out of date',
    'failed_updates': 'updates failed',
    'stalled_updates': 'updates stalled',
}


def product_kind(name):
    low = (name or '').lower()
    return 'edr' if any(p in low for p in EDR_PRODUCTS) else 'av'


def os_unsupported(name, end_of_support=None, today=None):
    """True / False / None (unknown)."""
    today = today or timezone.localdate()
    if end_of_support:
        return end_of_support < today
    low = (name or '').lower().strip()
    if not low:
        return None
    return any(p.search(low) for p in UNSUPPORTED_OS)


class Endpoint:
    """What the stored records say about one endpoint."""

    def __init__(self, key, name, is_server, asset=None):
        self.key, self.name, self.is_server, self.asset = key, name, is_server, asset
        self.devices = []          # RMMDevice rows
        self.os_name = getattr(asset, 'os_name', '') or ''
        self.end_of_support = getattr(asset, 'vendor_end_of_support', None)
        self.products = {}         # product name -> dict(status, kind)
        self.av_reported = False   # the source reports antivirus state (product or "not detected")
        self.last_seen = None
        self.observed_at = None
        self.connected = None
        self.reboot = None
        self.patch_status = None   # Datto patchStatus
        self.patches_pending = None
        self.last_patched = None
        self.sources = []

    def fresh(self, now):
        return bool(self.connected) and self.observed_at is not None and now - self.observed_at <= RMM_STALE


def _connected(conn):
    return bool(conn.is_active and conn.last_sync_at is not None
                and (conn.last_sync_status or '').lower() not in ('error', 'failed'))


def collect(org, now=None):
    """{endpoint_key: Endpoint} from assets and RMM devices (bounded)."""
    from assets.models import Asset
    from integrations import rmm_fields
    from integrations.models import RMMDevice
    now = now or timezone.now()
    endpoints = {}
    for a in Asset.objects.filter(organization=org, asset_type__in=ENDPOINT_ASSET_TYPES).only(
            'id', 'name', 'asset_type', 'os_name', 'os_version', 'vendor_end_of_support', 'organization_id')[
            :DEVICE_LIMIT]:
        endpoints[f'asset:{a.pk}'] = Endpoint(f'asset:{a.pk}', a.name, a.asset_type == 'server', a)
    devices = (RMMDevice.objects.filter(organization=org, ownership_status=RMMDevice.OWNERSHIP_RESOLVED)
               .exclude(device_type='network').select_related('connection', 'linked_asset')
               .order_by('pk')[:DEVICE_LIMIT])
    for d in devices:
        asset = d.linked_asset if d.linked_asset_id and d.linked_asset.organization_id == org.pk else None
        key = f'asset:{asset.pk}' if asset is not None else f'rmm:{d.pk}'
        ep = endpoints.get(key)
        if ep is None:
            ep = endpoints[key] = Endpoint(key, d.device_name, d.device_type == 'server'
                                           or (asset is not None and asset.asset_type == 'server'), asset)
        ep.is_server = ep.is_server or d.device_type == 'server'
        ep.devices.append(d)
        ep.os_name = ep.os_name or d.os_version or ''
        when = d.data_refreshed_at or d.last_synced_at
        connected = _connected(d.connection)
        ep.connected = connected if ep.connected is None else (ep.connected and connected)
        ep.observed_at = when if ep.observed_at is None or (when and when < ep.observed_at) else ep.observed_at
        if d.last_seen and (ep.last_seen is None or d.last_seen > ep.last_seen):
            ep.last_seen = d.last_seen
        ep.sources.append({'type': 'integrations.RMMDevice', 'id': d.pk,
                           'label': f'{d.connection.get_provider_type_display()} device "{d.device_name}"'})
        ptype = d.connection.provider_type
        raw = d.raw_data or {}
        if ptype in rmm_fields.PATCH_SOURCE:
            f = rmm_fields.facts(d)
            if f.get('reboot') is not None:
                ep.reboot = bool(f['reboot']) or bool(ep.reboot)
            fields = dict(f.get('patch_fields') or [])
            if 'Patch status' in fields:
                ep.patch_status = fields['Patch status']
            if fields.get('Patches pending') in ('Yes', 'No'):
                ep.patches_pending = fields['Patches pending'] == 'Yes'
            elif 'Approved, pending' in fields:
                ep.patches_pending = str(fields['Approved, pending']).strip() not in ('0', '')
            if f.get('last_patched'):
                ep.last_patched = f['last_patched']
        if ptype == 'datto_rmm' and isinstance(raw.get('antivirus'), dict):
            av = raw['antivirus']
            status = str(av.get('antivirusStatus') or '')
            product = str(av.get('antivirusProduct') or '').strip()[:120]
            if product or status:
                ep.av_reported = True
            if product and status != 'NotDetected':
                ep.products[product] = {'status': status, 'kind': product_kind(product)}
    return endpoints


def _candidate_reasons(ep, rows, policy, now):
    """Reasons from fresh, connected data or technician-entered dates only."""
    reasons = []
    fresh = ep.fresh(now)
    if fresh and ep.devices:
        limit = timedelta(hours=policy.checkin_hours(ep.is_server))
        if ep.last_seen is None or now - ep.last_seen > limit:
            reasons.append('agent_silent')
    for r in rows:
        observed = set(r.observed_states or [])
        if fresh and 'installed' in observed and 'running' not in observed:
            reasons.append('product_not_running')
        if r.definitions_out_of_date and fresh:
            reasons.append('definitions_out_of_date')
        if r.definitions_updated_at and now - r.definitions_updated_at > timedelta(days=policy.definitions_max_age_days):
            reasons.append('definitions_out_of_date')
        if r.engine_updated_at and now - r.engine_updated_at > timedelta(days=policy.engine_max_age_days):
            reasons.append('engine_out_of_date')
        if r.failed_updates:
            reasons.append('failed_updates')
        if r.stalled_updates:
            reasons.append('stalled_updates')
    if fresh and ep.patch_status == 'InstallError':
        reasons.append('failed_updates')
    if fresh and ep.patches_pending and ep.last_patched \
            and now - ep.last_patched > timedelta(days=policy.stalled_patch_days):
        reasons.append('stalled_updates')
    return list(dict.fromkeys(reasons))


def refresh_states(org, user=None, now=None, request=None):
    """Write EndpointProtectionState rows and finding-candidate observations
    from the stored records. Returns (endpoints, rows by endpoint key,
    summary)."""
    from ..models import ControlDefinition, EndpointFreshnessPolicy, EndpointProtectionState
    now = now or timezone.now()
    policy = EndpointFreshnessPolicy.get()
    endpoints = collect(org, now)
    summary = {'states': 0, 'candidates': 0, 'cleared': 0}
    existing = defaultdict(list)
    for r in EndpointProtectionState.objects.filter(organization=org):
        existing[r.endpoint_key].append(r)
    controls = {c.key: c for c in ControlDefinition.objects.filter(key__in=set(CANDIDATE_CONTROL.values()))}
    with transaction.atomic():
        for key, ep in endpoints.items():
            fresh = ep.fresh(now)
            reporting = fresh and ep.last_seen is not None and \
                now - ep.last_seen <= timedelta(hours=policy.checkin_hours(ep.is_server))
            by_product = {r.product: r for r in existing.get(key, [])}
            for product, info in ep.products.items():
                observed = ['installed']
                if info['status'].startswith('Running'):
                    observed.append('running')
                    if reporting:
                        observed.append('reporting')
                        if info['status'] == 'RunningAndUpToDate':
                            observed.append('updated')
                row = by_product.get(product)
                if row is None:
                    row = EndpointProtectionState(organization=org, product=product, product_kind=info['kind'],
                                                  created_by=user)
                    if ep.asset is not None:
                        row.asset = ep.asset
                    else:
                        row.rmm_device = ep.devices[0]
                    by_product[product] = row
                    existing[key].append(row)
                kept = [s for s in (row.protection_states or []) if s not in OBSERVABLE]
                row.observed_states = observed
                row.protection_states = [s for s in _ladder_keys() if s in set(observed) | set(kept)]
                row.definitions_out_of_date = info['status'] == 'RunningAndNotUpToDate' if info['status'] else None
                if row.provenance in ('unknown', 'integration_observed'):
                    row.set_provenance('integration_observed', ep.sources[:5])
            for row in by_product.values():
                row.endpoint_name = ep.name[:255]
                row.is_server = ep.is_server
                if ep.devices:
                    row.agent_last_seen = ep.last_seen
                    row.observed_at = ep.observed_at
                    row.source_connected = ep.connected
                    row.pending_reboot = ep.reboot
                    if ep.patch_status is not None:
                        row.failed_updates = 1 if ep.patch_status == 'InstallError' else 0
                    if ep.patches_pending is not None and ep.last_patched:
                        row.stalled_updates = bool(ep.patches_pending and now - ep.last_patched
                                                   > timedelta(days=policy.stalled_patch_days))
            rows = list(by_product.values())
            reasons = _candidate_reasons(ep, rows, policy, now) if (ep.is_server or policy.flag_workstations) else []
            flagged_at = _first_flagged(org, key, rows)
            if reasons and flagged_at is None:
                flagged_at = now
            severity = ''
            escalated = False
            if reasons:
                severity = 'high' if ep.is_server else 'medium'
                if now - flagged_at > timedelta(days=policy.escalation_days):
                    severity, escalated = SEVERITY_UP[severity], True
            for row in rows:
                row.finding_candidate = bool(reasons)
                row.candidate_reasons = reasons
                row.candidate_severity = severity
                row.first_flagged_at = flagged_at if reasons else None
                row.escalated = escalated
                row.updated_by = user
                row.save()
                summary['states'] += 1
            changed = _record_candidate(org, ep, reasons, severity, escalated, flagged_at, controls, user, now)
            summary['candidates' if reasons else 'cleared'] += changed
        if user is not None and (summary['states'] or summary['candidates'] or summary['cleared']):
            audit.record(user, 'update', org, f'Endpoint protection states refreshed ({summary["states"]} rows, '
                         f'{summary["candidates"]} new finding candidate(s))', event='threat_endpoint_refresh',
                         organization=org, request=request, extra=summary)
    rows_by_key = defaultdict(list)
    for r in EndpointProtectionState.objects.filter(organization=org):
        rows_by_key[r.endpoint_key].append(r)
    return endpoints, rows_by_key, summary


def _first_flagged(org, key, rows):
    """When the endpoint first became a candidate: the earliest of its
    protection rows and its live candidate observation."""
    from django.utils.dateparse import parse_datetime
    times = [r.first_flagged_at for r in rows if r.first_flagged_at]
    live = _live_candidate(org, key)
    if live is not None and live.raw_payload.get('finding_candidate') and live.raw_payload.get('first_flagged_at'):
        dt = parse_datetime(str(live.raw_payload['first_flagged_at']))
        if dt is not None:
            times.append(dt)
    return min(times) if times else None


def _ladder_keys():
    from .. import vocab
    return vocab.PROTECTION_STATE_KEYS


def _live_candidate(org, key):
    from ..models import Observation
    return (Observation.objects.filter(organization=org, adapter_key=CANDIDATE_ADAPTER, superseded_by__isnull=True,
                                       raw_payload__endpoint_key=key).order_by('-observed_at', '-pk').first())


def _record_candidate(org, ep, reasons, severity, escalated, flagged_at, controls, user, now):
    """Append a candidate observation when the endpoint's candidate state
    changed (new, different reasons, escalated, or cleared). Returns 1 when one
    was written."""
    from ..models import Observation
    live = _live_candidate(org, ep.key)
    live_payload = live.raw_payload if live is not None else {}
    if not reasons and not live_payload.get('finding_candidate'):
        return 0
    if reasons and live_payload.get('finding_candidate') and live_payload.get('reasons') == reasons \
            and live_payload.get('severity') == severity:
        return 0
    control = controls.get(CANDIDATE_CONTROL[reasons[0]]) if reasons else (live.control if live else None)
    payload = {
        'finding_candidate': bool(reasons), 'endpoint_key': ep.key, 'endpoint_name': ep.name[:255],
        'is_server': ep.is_server, 'reasons': reasons, 'reason_labels': [REASON_LABELS[r] for r in reasons],
        'severity': severity, 'escalated': escalated,
        'first_flagged_at': flagged_at.isoformat() if (reasons and flagged_at) else None,
        'dedup_key': f'endpoint-protection:{ep.key}', 'cleared': not reasons,
        'rmm_device_ids': [d.pk for d in ep.devices][:10],
    }
    text = ('Finding candidate: ' + '; '.join(REASON_LABELS[r] for r in reasons)) if reasons \
        else 'Finding candidate cleared: the stored data no longer shows the problem.'
    obs = Observation.objects.create(
        organization=org, control=control, asset=ep.asset, source='integration', adapter_key=CANDIDATE_ADAPTER,
        observed_at=now, last_sync_at=ep.observed_at, raw_status=text[:120], raw_payload=payload,
        normalized_status='failed' if reasons else 'unknown', confidence=70, is_confirmed=False,
        evidence_reference=';'.join(f'{s["type"]}:{s["id"]}' for s in ep.sources[:5])[:500], note=text[:2000],
        created_by=user, updated_by=user)
    if live is not None:
        live.superseded_by = obs
        live.save(update_fields=['superseded_by', 'updated_at'])
    return 1


def finding_candidates(org):
    """The live finding-candidate observations of `org` (for 118.17)."""
    from ..models import Observation
    return (Observation.objects.filter(organization=org, adapter_key=CANDIDATE_ADAPTER, superseded_by__isnull=True,
                                       raw_payload__finding_candidate=True)
            .select_related('asset', 'control').order_by('-observed_at'))


# --- aggregate proposals ------------------------------------------------------------------

def _aggregate(key, num, den, src, note, *, observed_at, connected, provenance='integration_observed',
               states=(), absent_confirmed=True, failed_if_zero=False, zero_state=None, scope=None, detail=None):
    state = coverage_state(num, den, absent_is_confirmed=absent_confirmed)
    if state is None:
        return None
    if num == 0 and zero_state:
        state = zero_state
    elif state == 'missing' and failed_if_zero:
        state = 'failed'
    if connected is False and state in ('missing', 'failed'):
        # A disconnected source shows the last data it had; that is not a
        # confirmed failure (unknown is not a failure), so it stays unknown.
        state = 'unknown'
    values = {'state': state, 'coverage_numerator': num, 'coverage_denominator': den, 'observed_at': observed_at,
              'source_connected': connected, 'evidence_source': 'integration' if provenance != 'manual'
              else 'document', 'evidence_confidence': 0.7}
    if states:
        values['protection_states'] = list(states)
    return Proposal(key, values, src[:10], note, scope=scope or scope_kwargs(), provenance=provenance,
                    observation_source='integration' if provenance != 'manual' else 'clientst0r_record',
                    detail=detail or {})


def proposals(org, now=None, refreshed=None):
    """(proposals, source lines). `refreshed` is the result of
    refresh_states() when the caller just ran it."""
    from .. import vocab
    from ..models import EndpointFreshnessPolicy
    now = now or timezone.now()
    policy = EndpointFreshnessPolicy.get()
    if refreshed is None:
        from ..models import EndpointProtectionState
        endpoints = collect(org, now)
        rows_by_key = defaultdict(list)
        for r in EndpointProtectionState.objects.filter(organization=org):
            rows_by_key[r.endpoint_key].append(r)
    else:
        endpoints, rows_by_key, _s = refreshed
    out = []
    sources = _sources(org, endpoints, now)
    rmm_src = [s for ep in endpoints.values() for s in ep.sources][:10]
    with_data = [ep for ep in endpoints.values() if rows_by_key.get(ep.key) or ep.av_reported]

    def oldest(eps):
        times = [ep.observed_at for ep in eps if ep.observed_at]
        manual = [r.observed_at or r.updated_at for ep in eps for r in rows_by_key.get(ep.key, [])
                  if r.provenance not in ('integration_observed', 'unknown')]
        times += [t for t in manual if t]
        return min(times) if times else None

    def connected(eps):
        flags = [ep.connected for ep in eps if ep.devices]
        return None if not flags else all(flags)

    def provenance(eps):
        return 'integration_observed' if any(ep.devices for ep in eps) else 'manual'

    def healthy(ep, kinds):
        best = None
        for r in rows_by_key.get(ep.key, []):
            if r.product_kind in kinds and set(HEALTHY) <= set(r.protection_states or []):
                if best is None or len(r.protection_states) > len(best):
                    best = list(r.protection_states)
        return best

    for key, kinds, label in (('endpoint-antivirus-coverage', ('av', 'edr', 'other'), 'antivirus or EDR'),
                              ('endpoint-edr-coverage', ('edr',), 'EDR')):
        if not with_data:
            break
        if kinds == ('edr',) and not any(r.product_kind == 'edr' for ep in with_data
                                         for r in rows_by_key.get(ep.key, [])):
            continue
        ladders = [healthy(ep, kinds) for ep in with_data]
        good = [lad for lad in ladders if lad]
        common = [s for s in vocab.PROTECTION_STATE_KEYS if good and all(s in lad for lad in good)]
        any_installed = any('installed' in (r.protection_states or []) for ep in with_data
                            for r in rows_by_key.get(ep.key, []) if r.product_kind in kinds)
        nothing_detected = not any_installed and all(ep.av_reported for ep in with_data)
        p = _aggregate(key, len(good), len(with_data), rmm_src,
                       f'{len(good)} of {len(with_data)} endpoints with protection data have {label} installed, '
                       'running, reporting and up to date.', observed_at=oldest(with_data),
                       connected=connected(with_data), provenance=provenance(with_data), states=common,
                       absent_confirmed=nothing_detected,
                       zero_state='partially_implemented' if any_installed else None)
        if p:
            out.append(p)
    installed = [ep for ep in with_data if any('installed' in (r.protection_states or [])
                                               for r in rows_by_key.get(ep.key, []))]
    if installed:
        running = [ep for ep in installed if any({'running', 'reporting'} <= set(r.protection_states or [])
                                                 for r in rows_by_key.get(ep.key, []))]
        p = _aggregate('endpoint-security-agent-operational', len(running), len(installed), rmm_src,
                       f'{len(running)} of {len(installed)} endpoints with a security product have it running and '
                       'reporting.', observed_at=oldest(installed), connected=connected(installed),
                       provenance=provenance(installed),
                       failed_if_zero=all(ep.fresh(now) for ep in installed),
                       zero_state=None if all(ep.fresh(now) for ep in installed) else 'partially_implemented')
        if p:
            out.append(p)
        known = [ep for ep in installed if any(r.definitions_out_of_date is not None or r.definitions_updated_at
                                               for r in rows_by_key.get(ep.key, []))]
        if known:
            limit = timedelta(days=policy.definitions_max_age_days)
            current = [ep for ep in known if all(
                not r.definitions_out_of_date and not (r.definitions_updated_at and now - r.definitions_updated_at
                                                       > limit)
                for r in rows_by_key.get(ep.key, []))]
            p = _aggregate('endpoint-security-intelligence-up-to-date', len(current), len(known), rmm_src,
                           f'{len(current)} of {len(known)} endpoints report current security intelligence '
                           f'(threshold {policy.definitions_max_age_days} days).', observed_at=oldest(known),
                           connected=connected(known), provenance=provenance(known), failed_if_zero=True)
            if p:
                out.append(p)
    rmm_eps = [ep for ep in endpoints.values() if ep.devices]
    if rmm_eps:
        ok = [ep for ep in rmm_eps if ep.last_seen and now - ep.last_seen
              <= timedelta(hours=policy.checkin_hours(ep.is_server))]
        p = _aggregate('endpoint-agent-communication-current', len(ok), len(rmm_eps), rmm_src,
                       f'{len(ok)} of {len(rmm_eps)} RMM agents checked in within the threshold '
                       f'(servers {policy.server_checkin_hours} h, workstations {policy.workstation_checkin_hours} h).',
                       observed_at=oldest(rmm_eps), connected=connected(rmm_eps), failed_if_zero=True)
        if p:
            out.append(p)
        _patch_proposals(out, rmm_eps, rmm_src, policy, now, oldest, connected)
    _os_proposal(out, endpoints, rmm_src, oldest, connected)
    _server_rows(out, endpoints, rows_by_key)
    _mdm_proposals(org, out, endpoints, sources, now)
    _software_proposals(org, out, sources, now)
    _detection_proposal(org, out, sources, now)
    return out, sources


def _patch_proposals(out, rmm_eps, src, policy, now, oldest, connected):
    status_known = [ep for ep in rmm_eps if ep.patch_status not in (None, '', 'NoPolicy', 'NoData')
                    or ep.patches_pending is not None]
    if status_known:
        patched = [ep for ep in status_known if ep.patch_status == 'FullyPatched'
                   or (ep.patch_status in (None, '') and ep.patches_pending is False)]
        p = _aggregate('endpoint-operating-system-security-updates', len(patched), len(status_known), src,
                       f'{len(patched)} of {len(status_known)} devices report no pending operating system updates.',
                       observed_at=oldest(status_known), connected=connected(status_known))
        if p:
            out.append(p)
    datto = [ep for ep in rmm_eps if ep.patch_status not in (None, '', 'NoPolicy', 'NoData')]
    if datto:
        ok = [ep for ep in datto if ep.patch_status != 'InstallError']
        p = _aggregate('endpoint-no-failed-updates', len(ok), len(datto), src,
                       f'{len(datto) - len(ok)} of {len(datto)} devices report failed update installs.',
                       observed_at=oldest(datto), connected=connected(datto), failed_if_zero=True)
        if p:
            out.append(p)
    reboot = [ep for ep in rmm_eps if ep.reboot is not None]
    if reboot:
        ok = [ep for ep in reboot if not ep.reboot]
        p = _aggregate('endpoint-pending-reboots-handled', len(ok), len(reboot), src,
                       f'{len(reboot) - len(ok)} of {len(reboot)} devices report a pending restart.',
                       observed_at=oldest(reboot), connected=connected(reboot), failed_if_zero=True)
        if p:
            out.append(p)
    stall = [ep for ep in rmm_eps if ep.patches_pending is not None and ep.last_patched]
    if stall:
        limit = timedelta(days=policy.stalled_patch_days)
        ok = [ep for ep in stall if not (ep.patches_pending and now - ep.last_patched > limit)]
        p = _aggregate('endpoint-no-stalled-updates', len(ok), len(stall), src,
                       f'{len(stall) - len(ok)} of {len(stall)} devices have pending updates and no install for more '
                       f'than {policy.stalled_patch_days} days.', observed_at=oldest(stall),
                       connected=connected(stall), failed_if_zero=True)
        if p:
            out.append(p)


def _os_proposal(out, endpoints, src, oldest, connected):
    today = timezone.localdate()
    known = [(ep, os_unsupported(ep.os_name, ep.end_of_support, today)) for ep in endpoints.values()]
    known = [(ep, flag) for ep, flag in known if flag is not None]
    if not known:
        return
    eps = [ep for ep, _f in known]
    ok = [ep for ep, flag in known if not flag]
    bad = [ep.name for ep, flag in known if flag][:10]
    p = _aggregate('endpoint-no-unsupported-operating-systems', len(ok), len(known),
                   src or [{'type': 'assets.Asset', 'id': None, 'label': 'Asset inventory'}],
                   f'{len(known) - len(ok)} of {len(known)} endpoints run an operating system without vendor '
                   'support' + (f' ({", ".join(bad)})' if bad else '') + '.',
                   observed_at=oldest(eps), connected=connected(eps),
                   provenance='integration_observed' if any(ep.devices for ep in eps) else 'manual',
                   failed_if_zero=True)
    if p:
        out.append(p)


def _server_rows(out, endpoints, rows_by_key):
    """Per-server rows (scope asset) carrying the product's own ladder, so one
    unhealthy server is not diluted by healthy workstations."""
    for key, rows in rows_by_key.items():
        ep = endpoints.get(key)
        if ep is None or not ep.is_server or ep.asset is None:
            continue
        for kind, control in (('edr', 'endpoint-edr-coverage'), ('av', 'endpoint-antivirus-coverage')):
            mine = [r for r in rows if r.product_kind == kind]
            if not mine:
                continue
            best = max(mine, key=lambda r: len(r.protection_states or []))
            states = list(best.protection_states or [])
            if not states:
                continue
            observed = set(best.observed_states or [])
            state = 'failed' if (ep.fresh(timezone.now()) and 'installed' in observed and 'running' not in observed) \
                else 'enabled_unverified'
            prov = best.provenance if best.provenance in ('integration_observed', 'manual', 'technician_verified') \
                else 'manual'
            values = {'state': state, 'protection_states': states, 'observed_at': best.observed_at or best.updated_at,
                      'source_connected': best.source_connected if prov == 'integration_observed' else None,
                      'evidence_source': 'integration' if prov == 'integration_observed' else 'technician',
                      'evidence_confidence': 0.7}
            out.append(Proposal(control, values, [{'type': 'threat_exposure.EndpointProtectionState', 'id': best.pk,
                                                   'label': str(best)}],
                                f'{best.product} on server {ep.name}: ' + ', '.join(states) + '.',
                                scope=scope_kwargs('asset', asset=ep.asset),
                                provenance='manual' if prov == 'technician_verified' else prov,
                                observation_source='integration' if prov == 'integration_observed'
                                else 'clientst0r_record'))


def _mdm_proposals(org, out, endpoints, sources, now):
    from mdm.models import MdmConnection, MdmDevice
    conns = list(MdmConnection.objects.filter(organization=org))
    devices = list(MdmDevice.objects.filter(organization=org, removed_at__isnull=True)
                   .only('id', 'asset_id', 'compliance', 'encrypted', 'observed_at', 'connection_id')[:DEVICE_LIMIT])
    if not conns and not devices:
        return
    by_conn = {c.pk: c for c in conns}
    for c in conns:
        ok = c.active and (c.last_sync_status or 'ok') == 'ok' and c.last_sync_at is not None
        sources.append(source_status(f'MDM "{c.name}"', c.last_sync_at, connected=ok, stale_after=RMM_STALE,
                                     now=now))
    connected = all(by_conn[d.connection_id].active and (by_conn[d.connection_id].last_sync_status or 'ok') == 'ok'
                    for d in devices if d.connection_id in by_conn) if devices else None
    times = [d.observed_at for d in devices if d.observed_at]
    observed = min(times) if times else None
    src = [{'type': 'mdm.MdmConnection', 'id': c.pk, 'label': f'MDM "{c.name}"'} for c in conns][:5]
    eligible = [ep for ep in endpoints.values() if ep.asset is not None and ep.asset.asset_type
                in WORKSTATION_ASSET_TYPES]
    if eligible and conns:
        enrolled_assets = {d.asset_id for d in devices if d.asset_id}
        num = sum(1 for ep in eligible if ep.asset.pk in enrolled_assets)
        p = _aggregate('endpoint-device-management-enrollment', num, len(eligible), src,
                       f'{num} of {len(eligible)} documented workstations, laptops and mobile devices are linked to an '
                       'MDM-enrolled device.', observed_at=observed, connected=connected, absent_confirmed=False)
        if p:
            out.append(p)
    known = [d for d in devices if d.compliance in ('compliant', 'noncompliant', 'grace')]
    if known:
        num = sum(1 for d in known if d.compliance == 'compliant')
        p = _aggregate('endpoint-device-compliance', num, len(known), src,
                       f'{num} of {len(known)} MDM devices with a compliance state are compliant.',
                       observed_at=observed, connected=connected)
        if p:
            out.append(p)
    enc = [d for d in devices if d.encrypted is not None]
    if enc:
        num = sum(1 for d in enc if d.encrypted)
        p = _aggregate('endpoint-disk-encryption', num, len(enc), src,
                       f'{num} of {len(enc)} MDM devices that report encryption are encrypted.',
                       observed_at=observed, connected=connected)
        if p:
            out.append(p)


def _software_proposals(org, out, sources, now):
    from django.db.models import Max

    from assets.models import SoftwarePolicy
    from integrations.models import RMMSoftware
    sw = RMMSoftware.objects.filter(organization=org, device__ownership_status='resolved')
    latest = sw.aggregate(latest=Max('last_synced_at'))['latest']
    if latest is None:
        return
    device_ids = set(sw.values_list('device_id', flat=True).distinct()[:DEVICE_LIMIT])
    if not device_ids:
        return
    sources.append(source_status('RMM software inventory', latest, connected=True, stale_after=RMM_STALE, now=now))
    src = [{'type': 'integrations.RMMSoftware', 'id': None, 'label': 'RMM software inventory'}]
    policies = list(SoftwarePolicy.objects.filter(Q(organization=org) | Q(organization__isnull=True),
                                                  is_active=True).only('id', 'pattern', 'action')[:50])
    deny = [p.pattern.lower() for p in policies if p.action == 'deny' and p.pattern]
    approved = [p.pattern.lower() for p in policies if p.action == 'require' and p.pattern]
    if deny:
        hit = set()
        for pat in deny:
            hit |= set(sw.filter(name__icontains=pat).values_list('device_id', flat=True).distinct()[:DEVICE_LIMIT])
        num = len(device_ids - hit)
        p = _aggregate('endpoint-unauthorized-software-controlled', num, len(device_ids), src,
                       f'{len(hit & device_ids)} of {len(device_ids)} inventoried devices have software matching '
                       f'{len(deny)} deny rule(s).', observed_at=latest, connected=True, provenance='integration_observed')
        if p:
            out.append(p)
    found = defaultdict(set)
    q = Q()
    for tool in REMOTE_TOOLS:
        q |= Q(name__icontains=tool)
    for dev_id, name in sw.filter(q).values_list('device_id', 'name')[:5000]:
        low = name.lower()
        if any(a in low for a in approved):
            continue
        found[dev_id].add(name[:60])
    num = len(device_ids - set(found))
    tools = sorted({n for names in found.values() for n in names})[:8]
    p = _aggregate('endpoint-unauthorized-remote-support-tools-absent', num, len(device_ids), src,
                   f'{len(found)} of {len(device_ids)} inventoried devices have remote support tools not on the approved '
                   '(required software) list' + (f': {", ".join(tools)}' if tools else '') + '.',
                   observed_at=latest, connected=True, detail={'remote_tools_found': tools})
    if p:
        out.append(p)


def _detection_proposal(org, out, sources, now):
    from core.feature_gates import feature_on
    if not feature_on('security_alerts_enabled'):
        return
    from security_alerts.models import SecurityAlert, SecurityVendorConnection
    conns = list(SecurityVendorConnection.objects.filter(
        Q(client_org=org) | Q(client_org__isnull=True, organization=org), is_active=True,
        category__in=('edr', 'av')).only('id', 'name', 'last_sync_at', 'last_sync_status')[:10])
    if not conns:
        return
    newest = max([c.last_sync_at for c in conns if c.last_sync_at] or [None], key=lambda x: x or now - timedelta(days=9999))
    ok = any(c.last_sync_at and c.last_sync_status != 'error' and now - c.last_sync_at <= timedelta(hours=48)
             for c in conns)
    for c in conns:
        sources.append(source_status(f'Security connection "{c.name}"', c.last_sync_at,
                                     connected=c.last_sync_status != 'error', stale_after=timedelta(hours=48),
                                     now=now))
    open_alerts = SecurityAlert.objects.filter(
        Q(client_org=org) | Q(client_org__isnull=True, organization=org), status__in=('new', 'acknowledged'),
        severity__in=('high', 'critical')).count()
    state = 'failed' if open_alerts else 'enabled_unverified'
    out.append(Proposal('endpoint-no-active-security-detections',
                        {'state': state, 'observed_at': newest, 'source_connected': ok,
                         'evidence_source': 'integration', 'evidence_confidence': 0.7},
                        [{'type': 'security_alerts.SecurityVendorConnection', 'id': c.pk, 'label': c.name}
                         for c in conns][:5],
                        f'{open_alerts} open high or critical security detection(s).', detail={'open': open_alerts}))


def _sources(org, endpoints, now):
    from integrations.models import RMMConnection
    out = []
    for c in RMMConnection.objects.filter(organization=org).only(
            'id', 'name', 'provider_type', 'is_active', 'last_sync_at', 'last_sync_status')[:10]:
        out.append(source_status(f'{c.get_provider_type_display()} "{c.name}"', c.last_sync_at,
                                 connected=_connected(c), stale_after=RMM_STALE, now=now,
                                 note='' if _connected(c) else 'inactive or the last sync failed'))
    return out


def sources(org, now=None):
    now = now or timezone.now()
    return _sources(org, {}, now)


def checkin_days(policy, is_server):
    return max(1, math.ceil(policy.checkin_hours(is_server) / 24))
