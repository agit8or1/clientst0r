"""116.17 observed state: what existing integration records show for a customer.

Only records Clientst0r already holds are read — nothing here calls an
external service, and nothing is stored: every observation is built at
display time with its source and the time the data was collected. An area
with no matching integration data has no observation and the page says
"no integration data".

Sources (all optional; a standalone install simply has none of them):

* security_alerts.SecurityVendorConnection (EDR / AV / firewall connections
  pinned to the customer): connection present, last sync time and status.
  A connection shows the vendor console reports to Clientst0r; it does not
  say every device is covered, and the summary says so.
* security_alerts.SIEMWebhookEndpoint: an active endpoint and when it last
  received an event.
* integrations.RMMDevice raw data, through the per-provider field maps in
  integrations.rmm_fields (patch facts), and Datto RMM's ``antivirus``
  block (antivirusProduct / antivirusStatus) — the only RMM payload
  Clientst0r stores that carries antivirus state.
* integrations.M365Connection cached sync data: conditional access policies
  (state, MFA grant control) and Entra device compliance (isCompliant).
* assets.SoftwarePolicy deny rules checked against integrations.RMMSoftware.

Security connections and SIEM endpoints are skipped while the security alerts module is
switched off (Settings → Modules).
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import timedelta

from django.db.models import Max, Q
from django.utils import timezone

# How old integration data may be before it is shown as stale.
SECURITY_SYNC_STALE = timedelta(hours=48)
RMM_STALE = timedelta(days=7)
M365_STALE = timedelta(days=7)
SIEM_STALE = timedelta(days=30)

DEVICE_SCAN_LIMIT = 500
DENY_POLICY_LIMIT = 25

# Observation statuses (the observed column's own vocabulary; never "compliant").
OBSERVED = 'observed'        # data present and recent, nothing wrong seen
GAP = 'gap'                  # data present and recent, shows a problem
STALE = 'stale'              # data present but too old, or the last sync failed
INCONCLUSIVE = 'inconclusive'  # data present but cannot answer the question
STATUS_LABELS = {OBSERVED: 'Observed', GAP: 'Observed gap', STALE: 'Stale data', INCONCLUSIVE: 'Inconclusive'}
STATUS_TONES = {OBSERVED: 'info', GAP: 'danger', STALE: 'warn', INCONCLUSIVE: 'neutral'}


@dataclass
class Observation:
    area: str
    status: str
    summary: str
    source: str
    observed_at: object = None

    @property
    def label(self):
        return STATUS_LABELS[self.status]

    @property
    def tone(self):
        return STATUS_TONES[self.status]


def _feature(field):
    from core.feature_gates import feature_on
    return feature_on(field)


def _age_status(when, limit, now, ok=OBSERVED):
    if when is None or now - when > limit:
        return STALE
    return ok


def observations_for(org, now=None) -> dict:
    """{area: [Observation, ...]} for `org`. Areas without data are absent."""
    now = now or timezone.now()
    out: dict = {}

    def add(obs):
        out.setdefault(obs.area, []).append(obs)

    if _feature('security_alerts_enabled'):
        for obs in _security_connections(org, now):
            add(obs)
        for obs in _siem(org, now):
            add(obs)
    # RMM and Microsoft 365 data exist only when such a connection was set up;
    # neither has a module switch.
    for obs in _rmm_devices(org, now):
        add(obs)
    for obs in _software_policies(org, now):
        add(obs)
    for obs in _m365(org, now):
        add(obs)
    return out


# -- security vendor connections ------------------------------------------------------

def _security_connections(org, now):
    from security_alerts.models import SecurityVendorConnection as SVC
    rows = (SVC.objects.filter(Q(client_org=org) | Q(client_org__isnull=True, organization=org), is_active=True)
            .only('id', 'name', 'provider', 'category', 'last_sync_at', 'last_sync_status', 'sync_enabled')
            .order_by('name')[:20])
    for c in rows:
        area = 'firewall' if c.category == 'firewall' else 'edr_av'
        source = f'{c.get_provider_display()} connection "{c.name}"'
        if c.last_sync_status == 'error':
            status, summary = STALE, 'The last sync failed; the connection is configured but not reporting.'
        elif c.last_sync_at is None:
            status, summary = STALE, 'Connection configured; it has never synced.'
        else:
            status = _age_status(c.last_sync_at, SECURITY_SYNC_STALE, now)
            summary = ('The console reports to Clientst0r. Device coverage is not reported by this integration.'
                       if status == OBSERVED else 'No sync for more than 48 hours.')
        yield Observation(area, status, summary, source, c.last_sync_at)


def _siem(org, now):
    from security_alerts.models import SIEMWebhookEndpoint as SIEM
    rows = (SIEM.objects.filter(Q(client_org=org) | Q(client_org__isnull=True, organization=org), is_active=True)
            .only('id', 'name', 'last_seen_at', 'received_count').order_by('name')[:10])
    for e in rows:
        if e.last_seen_at is None:
            yield Observation('siem_logging', STALE, 'Endpoint configured; it has never received an event.',
                              f'SIEM endpoint "{e.name}"', None)
            continue
        status = _age_status(e.last_seen_at, SIEM_STALE, now)
        summary = (f'Receiving events ({e.received_count} so far).' if status == OBSERVED
                   else 'No event received for more than 30 days.')
        yield Observation('siem_logging', status, summary, f'SIEM endpoint "{e.name}"', e.last_seen_at)


# -- RMM devices ----------------------------------------------------------------------

def _rmm_devices(org, now):
    from integrations import rmm_fields
    from integrations.models import RMMDevice
    devices = list(
        RMMDevice.objects.filter(organization=org, ownership_status=RMMDevice.OWNERSHIP_RESOLVED)
        .select_related('connection')
        .only('id', 'raw_data', 'data_refreshed_at', 'last_synced_at', 'connection__id',
              'connection__provider_type')
        .order_by('pk')[:DEVICE_SCAN_LIMIT + 1])
    if not devices:
        return
    truncated = len(devices) > DEVICE_SCAN_LIMIT
    devices = devices[:DEVICE_SCAN_LIMIT]
    scope = f'first {DEVICE_SCAN_LIMIT} ' if truncated else ''

    # Patch management: devices whose provider's payload carries patch facts.
    patch_devices, pending, providers, times = 0, 0, set(), []
    av_devices, av_ok, av_products, av_times = 0, 0, set(), []
    for d in devices:
        ptype = d.connection.provider_type
        when = d.data_refreshed_at or d.last_synced_at
        if ptype in rmm_fields.PATCH_SOURCE:
            f = rmm_fields.facts(d)
            fields = dict(f.get('patch_fields') or [])
            if f.get('last_patched') or fields or f.get('reboot') is not None:
                patch_devices += 1
                providers.add(d.connection.get_provider_type_display())
                times.append(when)
                if (fields.get('Patches pending') == 'Yes' or str(fields.get('Approved, pending', '0')) not in ('0', '')
                        or f.get('reboot') is True):
                    pending += 1
        if ptype == 'datto_rmm':
            av = (d.raw_data or {}).get('antivirus')
            if isinstance(av, dict) and (av.get('antivirusProduct') or av.get('antivirusStatus')):
                av_devices += 1
                av_times.append(when)
                if av.get('antivirusProduct'):
                    av_products.add(str(av['antivirusProduct'])[:60])
                if str(av.get('antivirusStatus') or '') == 'RunningAndUpToDate':
                    av_ok += 1

    if patch_devices:
        times = [t for t in times if t]
        oldest, newest = (min(times), max(times)) if times else (None, None)
        status = _age_status(newest, RMM_STALE, now, ok=GAP if pending else OBSERVED)
        summary = (f'{patch_devices} of the {scope}{len(devices)} RMM devices report patch data; '
                   f'{pending} report pending patches or a pending restart.')
        if oldest and newest and oldest != newest:
            summary += f' Data collected between {oldest:%Y-%m-%d} and {newest:%Y-%m-%d}.'
        yield Observation('patch_mgmt', status, summary, 'RMM device data (' + ', '.join(sorted(providers)) + ')',
                          oldest)
    if av_devices:
        av_times = [t for t in av_times if t]
        oldest = min(av_times) if av_times else None
        newest = max(av_times) if av_times else None
        bad = av_devices - av_ok
        status = _age_status(newest, RMM_STALE, now, ok=GAP if bad else OBSERVED)
        summary = (f'{av_ok} of {av_devices} Datto RMM devices report antivirus running and up to date'
                   + (f' ({", ".join(sorted(av_products)[:3])})' if av_products else '') + '.')
        yield Observation('edr_av', status, summary, 'Datto RMM device antivirus status', oldest)


def _software_policies(org, now):
    from assets.models import SoftwarePolicy
    from integrations.models import RMMSoftware
    sw = RMMSoftware.objects.filter(organization=org, device__ownership_status='resolved')
    latest = sw.aggregate(latest=Max('last_synced_at'))['latest']
    if latest is None:
        return
    policies = list(SoftwarePolicy.objects.filter(Q(organization=org) | Q(organization__isnull=True),
                                                  is_active=True, action='deny')
                    .only('id', 'pattern', 'name').order_by('pk')[:DENY_POLICY_LIMIT])
    if not policies:
        return
    devices = set()
    hit = 0
    for p in policies:
        if not p.pattern:
            continue
        ids = set(sw.filter(name__icontains=p.pattern).values_list('device_id', flat=True).distinct()[:1000])
        if ids:
            hit += 1
            devices |= ids
    status = _age_status(latest, RMM_STALE, now, ok=GAP if devices else OBSERVED)
    if devices:
        summary = f'{len(devices)} devices have software matching {hit} of {len(policies)} deny rules.'
    else:
        summary = f'No device has software matching the {len(policies)} deny rules.'
    yield Observation('app_control', status, summary, 'RMM software inventory against software policies', latest)


# -- Microsoft 365 ----------------------------------------------------------------------

def _m365(org, now):
    from integrations.models import M365Connection
    rows = (M365Connection.objects.filter(organization=org, is_active=True)
            .values('id', 'name', 'last_sync_at', 'last_sync_status', 'cached_data__conditional_access_policies',
                    'cached_data__devices')
            .order_by('name')[:5])
    for row in rows:
        when = row['last_sync_at']
        source = f'Microsoft 365 "{row["name"]}" sync'
        failed = (row['last_sync_status'] or '').lower() in ('error', 'failed')
        policies = row['cached_data__conditional_access_policies']
        if isinstance(policies, list):
            yield from _m365_policies(policies, when, now, source, failed)
        devices = row['cached_data__devices']
        if isinstance(devices, list) and devices:
            compliant = sum(1 for d in devices if isinstance(d, dict) and d.get('isCompliant') is True)
            noncompliant = sum(1 for d in devices if isinstance(d, dict) and d.get('isCompliant') is False)
            unknown = len(devices) - compliant - noncompliant
            status = STALE if failed else _age_status(when, M365_STALE, now, ok=GAP if noncompliant else OBSERVED)
            yield Observation('device_compliance', status,
                              f'{compliant} of {len(devices)} Entra devices compliant, {noncompliant} not compliant, '
                              f'{unknown} without a compliance state.', source, when)


def _requires_mfa(policy):
    grant = policy.get('grantControls') or {}
    controls = [str(c).lower() for c in (grant.get('builtInControls') or [])]
    return 'mfa' in controls or bool(grant.get('authenticationStrength'))


def _m365_policies(policies, when, now, source, failed):
    policies = [p for p in policies if isinstance(p, dict)]
    enabled = [p for p in policies if p.get('state') == 'enabled']
    report_only = [p for p in policies if p.get('state') == 'enabledForReportingButNotEnforced']
    if failed:
        status_ok = STALE
    else:
        status_ok = None
    if not policies:
        # Graph returns an empty list both when there are none and when the
        # app lacks Policy.Read.All, so this cannot say which.
        yield Observation('conditional_access', status_ok or INCONCLUSIVE,
                          'The last sync returned no conditional access policies (none exist, or the app '
                          'registration cannot read them).', source, when)
        return
    status = status_ok or _age_status(when, M365_STALE, now, ok=OBSERVED if enabled else GAP)
    yield Observation('conditional_access', status,
                      f'{len(enabled)} enabled and {len(report_only)} report-only of {len(policies)} conditional '
                      'access policies.', source, when)
    mfa = [p for p in enabled if _requires_mfa(p)]
    status = status_ok or _age_status(when, M365_STALE, now, ok=OBSERVED if mfa else GAP)
    names = ', '.join(str(p.get('displayName') or '')[:60] for p in mfa[:3])
    yield Observation('mfa', status,
                      (f'{len(mfa)} enabled conditional access policies require MFA' + (f' ({names}).' if names else '.'))
                      if mfa else 'No enabled conditional access policy requires MFA (per-user MFA and security '
                                  'defaults are not reported by this sync).', source, when)


# -- related records (references, not observations) -------------------------------------

def related_for(org) -> dict:
    """{area: [(text, url)]}: records other modules already keep that bear on
    an area — shown as links, never copied into the control."""
    from django.urls import reverse
    out: dict = {}
    try:
        from assets.models import SoftwarePolicy
        n = SoftwarePolicy.objects.filter(Q(organization=org) | Q(organization__isnull=True), is_active=True).count()
        if n:
            out.setdefault('app_control', []).append((f'{n} software policies (allow / deny rules)', ''))
    except Exception:  # noqa: BLE001 — a missing optional module never breaks the page
        pass
    try:
        from compliance.models import OrganizationCompliance
        names = list(OrganizationCompliance.objects.filter(organization=org)
                     .values_list('framework__name', flat=True)[:6])
        if names:
            out.setdefault('regulatory', []).append(
                ('Compliance frameworks: ' + ', '.join(names), reverse('compliance:org_dashboard', args=[org.pk])))
    except Exception:  # noqa: BLE001
        pass
    # 116.42: backup protection is documented in the Backup & DR tab.
    out.setdefault('backup_protection', []).append(
        ('Backup plans and restore tests: Backup & DR tab',
         reverse('accounts:organization_detail', args=[org.pk]) + '?tab=backup'))
    try:
        from .models import CustomerVendorAccount
        ins = list(CustomerVendorAccount.objects.filter(organization=org, archived=False,
                                                        vendor__category='cyber_insurance')
                   .select_related('vendor').only('id', 'organization_id', 'vendor__name')[:3])
        for a in ins:
            out.setdefault('cyber_insurance', []).append(
                (f'Cyber insurance vendor: {a.vendor.name}',
                 reverse('customer360:vendor_account_detail', args=[org.pk, a.pk])))
    except Exception:  # noqa: BLE001
        pass
    return out
