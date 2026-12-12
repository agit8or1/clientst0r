"""Remote access inventory (118.9, section 9): tool detection from the
locally held RMM software inventory, the approved-software check and the
customer-wide remote access controls derived from the documented methods.

Detection reads ``integrations.RMMSoftware`` rows the RMM sync already
stored; it never calls the RMM. A detection is an observation with
provenance ``integration_observed``: it is listed for a technician, never
acted on, and nothing is deleted because of it (a tool that disappears from
the inventory is marked "no longer observed", not removed). When the RMM
data is stale or the connection is down, detections and the controls derived
from them are passed on with ``source_connected=False``, so they read as
stale and never as healthy.

"Unrestricted public RDP without MFA" maps to the engine's critical override
``public_rdp_without_mfa`` (threat_exposure.scoring.constants.
OVERRIDE_PUBLIC_RDP_NO_MFA) through the control "No public Remote Desktop
without MFA": a confirmed condition sets the control to Failed, which the
engine treats as a confirmed failing control with that override key. An
undetermined condition (MFA or source restriction unknown) stays Unknown and
never triggers the override.
"""
from __future__ import annotations

from datetime import date, timedelta

from django.db import transaction
from django.db.models import Max
from django.utils import timezone

from . import audit
from .network import autofill_control, control_by_title
from .scoring import constants as C

CATEGORY = 'remote_access'
SYNC_STALE = timedelta(days=7)
ABANDONED_AFTER = timedelta(days=60)
REVIEW_INTERVAL = timedelta(days=365)
DEVICE_LIST_CAP = 25
OPEN_STATUSES = ('open', 'acknowledged')

# Known remote access tools: (key, label, method type, name fragments).
TOOL_CATALOG = (
    ('teamviewer', 'TeamViewer', 'remote_support', ('teamviewer',)),
    ('anydesk', 'AnyDesk', 'remote_support', ('anydesk',)),
    ('screenconnect', 'ScreenConnect (ConnectWise Control)', 'remote_support',
     ('screenconnect', 'connectwise control')),
    ('splashtop', 'Splashtop', 'remote_support', ('splashtop',)),
    ('logmein', 'LogMeIn', 'remote_support', ('logmein',)),
    ('goto_resolve', 'GoTo Resolve / GoToAssist', 'remote_support', ('gotoassist', 'goto resolve', 'gotomypc')),
    ('remotepc', 'RemotePC', 'remote_support', ('remotepc',)),
    ('chrome_remote_desktop', 'Chrome Remote Desktop', 'remote_support', ('chrome remote desktop',)),
    ('vnc', 'VNC (RealVNC, TightVNC, UltraVNC, TigerVNC)', 'remote_support',
     ('realvnc', 'tightvnc', 'ultravnc', 'tigervnc', 'vnc server', 'vnc viewer')),
    ('rustdesk', 'RustDesk', 'remote_support', ('rustdesk',)),
    ('zoho_assist', 'Zoho Assist', 'remote_support', ('zoho assist',)),
    ('beyondtrust', 'BeyondTrust / Bomgar', 'remote_support', ('beyondtrust', 'bomgar')),
    ('dameware', 'DameWare', 'remote_support', ('dameware',)),
    ('radmin', 'Radmin', 'remote_support', ('radmin',)),
    ('nomachine', 'NoMachine', 'remote_support', ('nomachine',)),
    ('parsec', 'Parsec', 'remote_support', ('parsec',)),
    ('supremo', 'Supremo', 'remote_support', ('supremo',)),
    ('aeroadmin', 'AeroAdmin', 'remote_support', ('aeroadmin',)),
    ('ammyy', 'Ammyy Admin', 'remote_support', ('ammyy',)),
    ('remote_utilities', 'Remote Utilities', 'remote_support', ('remote utilities',)),
    ('isl_online', 'ISL Online', 'remote_support', ('isl online', 'isl light')),
    ('meshcentral', 'MeshCentral / Mesh Agent', 'rmm', ('meshcentral', 'mesh agent', 'meshagent')),
    ('atera', 'Atera agent', 'rmm', ('atera',)),
    ('ninjaone', 'NinjaOne agent', 'rmm', ('ninjarmm', 'ninjaone')),
    ('datto_rmm', 'Datto RMM agent', 'rmm', ('datto rmm', 'centrastage')),
    ('kaseya', 'Kaseya agent', 'rmm', ('kaseya',)),
    ('nable', 'N-able agent', 'rmm', ('n-able', 'n-central', 'take control agent', 'solarwinds msp')),
    ('tactical_rmm', 'Tactical RMM agent', 'rmm', ('tactical rmm', 'tacticalagent')),
    ('connectwise_automate', 'ConnectWise Automate agent', 'rmm', ('labtech', 'connectwise automate')),
    ('action1', 'Action1 agent', 'rmm', ('action1',)),
    ('syncro', 'Syncro agent', 'rmm', ('syncro',)),
    ('pulseway', 'Pulseway agent', 'rmm', ('pulseway',)),
)
TOOL_LABELS = {k: label for k, label, _t, _p in TOOL_CATALOG}


def match_tool(name):
    """The catalog entry whose name fragment occurs in a software name."""
    low = (name or '').lower()
    for key, label, mtype, patterns in TOOL_CATALOG:
        if any(p in low for p in patterns):
            return key, label, mtype, patterns
    return None


def rmm_source(org):
    """(connected, last_sync_at) of the RMM connections that hold this
    customer's devices; (None, None) without any RMM data (standalone)."""
    from integrations.models import RMMConnection
    conns = list(RMMConnection.objects.filter(devices__organization=org).distinct())
    if not conns:
        return None, None
    now = timezone.now()
    syncs = [c.last_sync_at for c in conns if c.last_sync_at]
    last = max(syncs) if syncs else None
    connected = any(
        c.is_active and c.last_sync_at and now - c.last_sync_at <= SYNC_STALE
        and not any(w in (c.last_sync_status or '').lower() for w in ('error', 'fail'))
        for c in conns)
    return connected, last


def _method_mentions(method, patterns):
    text = f'{method.product} {method.name}'.lower()
    return any(p and p in text for p in patterns)


class RemoteDetectionRun:
    """Audit target of a detection run."""
    pk = None

    def __str__(self):
        return 'Remote access tool detection'


def detect(org, user=None, request=None):
    """Classify the remote access tools in the customer's RMM software
    inventory. Returns a summary dict. Nothing is deleted."""
    from integrations.models import RMMSoftware

    from .models import ApprovedRemoteTool, RemoteAccessMethod, RemoteToolDetection
    now = timezone.now()
    connected, last_sync = rmm_source(org)
    approved = list(ApprovedRemoteTool.objects.filter(organization=org, is_active=True))
    has_approved_list = any(a.status == 'approved' for a in approved)
    methods = [m for m in RemoteAccessMethod.objects.filter(organization=org) if m.is_active]

    groups = {}
    rows = (RMMSoftware.objects.filter(organization=org, device__ownership_status='resolved')
            .values('id', 'name', 'last_synced_at', 'device_id', 'device__device_name', 'device__last_seen')
            .order_by('pk'))
    for r in rows.iterator():
        name = r['name'] or ''
        hit = match_tool(name)
        entry = None
        if hit is None:
            entry = next((a for a in approved if a.matches(name)), None)
            if entry is None:
                continue
            hit = (f'custom-{entry.pk}', entry.name, entry.method_type or 'remote_support', (entry.pattern,))
        key, label, mtype, patterns = hit
        g = groups.setdefault(key, {'label': label, 'type': mtype, 'patterns': patterns, 'names': set(),
                                    'devices': {}, 'last': None, 'sw_ids': [], 'entry': entry})
        g['names'].add(name[:120])
        g['sw_ids'].append(r['id'])
        if r['last_synced_at'] and (g['last'] is None or r['last_synced_at'] > g['last']):
            g['last'] = r['last_synced_at']
        g['devices'][r['device_id']] = (r['device__device_name'] or '', r['device__last_seen'])

    results = {}
    for key, g in groups.items():
        names = sorted(g['names'])
        entry = g['entry'] or next((a for a in approved if a.matches(g['label']) or any(a.matches(n) for n in names)),
                                   None)
        documented = [m for m in methods if _method_mentions(m, g['patterns'])
                      or (entry is not None and _method_mentions(m, (entry.pattern,)))]
        flags, reasons = [], []
        if entry is not None and entry.status == 'prohibited':
            flags.append('unauthorized')
            reasons.append(f'On the prohibited list ("{entry.name}").')
        elif has_approved_list and (entry is None or entry.status != 'approved'):
            flags.append('unauthorized')
            reasons.append('Not on the customer\'s approved remote access software list.')
        if any(m.authorization == 'unauthorized' for m in documented) and 'unauthorized' not in flags:
            flags.append('unauthorized')
            reasons.append('The documented method is marked unauthorized.')
        seen = [ls for _n, ls in g['devices'].values() if ls]
        if seen and len(seen) == len(g['devices']) and all(now - ls > ABANDONED_AFTER for ls in seen):
            flags.append('abandoned')
            reasons.append(f'Every device carrying it was last seen more than {ABANDONED_AFTER.days} days ago.')
        if not documented:
            flags.append('undocumented')
            reasons.append('No documented remote access method names this tool.')
        results[key] = {'g': g, 'entry': entry, 'documented': documented, 'flags': flags, 'reasons': reasons}

    # Redundant: more than one tool serving the same purpose. The approved
    # or documented tool on the most devices is kept; the others are flagged.
    by_type = {}
    for key, res in results.items():
        if 'unauthorized' not in res['flags'] and res['g']['type'] in ('remote_support', 'rmm'):
            by_type.setdefault(res['g']['type'], []).append(key)
    for mtype, keys in by_type.items():
        if len(keys) < 2:
            continue
        keys.sort(key=lambda k: (not (results[k]['documented'] or (results[k]['entry'] and
                                                                  results[k]['entry'].status == 'approved')),
                                 -len(results[k]['g']['devices']), k))
        for k in keys[1:]:
            results[k]['flags'].append('redundant')
            results[k]['reasons'].append(
                f'Another {"remote support tool" if mtype == "remote_support" else "RMM agent"} '
                f'({results[keys[0]]["g"]["label"]}) serves the same purpose.')

    order = ('unauthorized', 'abandoned', 'redundant', 'undocumented')
    touched = set()
    counts = {k: 0 for k in order}
    counts['approved'] = 0
    with transaction.atomic():
        existing = {d.tool_key: d for d in RemoteToolDetection.objects.select_for_update().filter(organization=org)}
        for key, res in results.items():
            g = res['g']
            cls = next((f for f in order if f in res['flags']), 'approved')
            counts[cls] += 1
            devices = sorted(g['devices'].items(), key=lambda kv: kv[1][0].lower())
            dev_list = [{'id': did, 'name': n[:120], 'last_seen': ls.isoformat() if ls else None}
                        for did, (n, ls) in devices[:DEVICE_LIST_CAP]]
            sources = [{'type': 'integrations.RMMSoftware', 'id': i, 'label': 'RMM software inventory'}
                       for i in g['sw_ids'][:10]]
            _upsert_detection(org, existing, key, user, now, touched, {
                'tool_name': g['label'][:200], 'method_type': g['type'] or '', 'classification': cls,
                'flags': res['flags'], 'reason': ' '.join(res['reasons']), 'software_names': sorted(g['names'])[:20],
                'device_count': len(g['devices']), 'devices': dev_list, 'last_seen_at': g['last'],
                'last_sync_at': last_sync, 'source_connected': connected,
                'approved_tool': res['entry'], 'method': res['documented'][0] if res['documented'] else None,
            }, sources)
        # A documented RMM / remote support method whose tool no fresh
        # inventory shows any more may be abandoned.
        if groups or rows.exists():
            for m in methods:
                if m.method_type not in ('rmm', 'remote_support', 'unattended') or not (m.product or '').strip():
                    continue
                if connected is not True:
                    continue
                hit = match_tool(m.product)
                patterns = hit[3] if hit else ((m.product or '').strip().lower(),)
                if any(_method_mentions(m, results[k]['g']['patterns']) for k in results) or \
                        (hit and hit[0] in results):
                    continue
                counts['abandoned'] += 1
                _upsert_detection(org, existing, f'method-{m.pk}', user, now, touched, {
                    'tool_name': (m.product or m.name)[:200], 'method_type': m.method_type,
                    'classification': 'abandoned', 'flags': ['abandoned'],
                    'reason': 'Documented as a remote access method, but the RMM software inventory no longer '
                              f'shows it on any device ({", ".join(patterns)[:80]}).',
                    'software_names': [], 'device_count': 0, 'devices': [], 'last_seen_at': None,
                    'last_sync_at': last_sync, 'source_connected': connected, 'approved_tool': None, 'method': m,
                }, [{'type': 'threat_exposure.RemoteAccessMethod', 'id': m.pk, 'label': m.name[:120]}])
        for key, d in existing.items():
            if key not in touched and d.status in OPEN_STATUSES + ('documented',):
                d.status = 'resolved'
                d.review_note = (d.review_note + '\n' if d.review_note else '') + \
                    f'No longer observed in the RMM inventory on {now:%Y-%m-%d}.'
                d.save(update_fields=['status', 'review_note', 'updated_at'])
    summary = {'tools': len(results), 'connected': connected, 'last_sync_at': last_sync, **counts}
    if user is not None:
        audit.record(user, 'update', RemoteDetectionRun(),
                     f'Remote access tool detection: {len(results)} tools in the RMM inventory',
                     event='threat_remote_detection', organization=org, request=request,
                     extra={k: (v.isoformat() if hasattr(v, 'isoformat') else v) for k, v in summary.items()})
    derive_controls(org, user=user)
    return summary


def _upsert_detection(org, existing, key, user, now, touched, values, sources):
    from .models import RemoteToolDetection
    touched.add(key)
    d = existing.get(key)
    if d is None:
        d = RemoteToolDetection(organization=org, tool_key=key, first_seen_at=now, created_by=user)
        existing[key] = d
    elif d.status == 'resolved':
        d.status = 'open'
    for k, v in values.items():
        setattr(d, k, v)
    if values['classification'] == 'approved' and d.status in OPEN_STATUSES:
        d.status = 'documented'
    elif values['classification'] != 'approved' and d.status == 'documented':
        d.status = 'open'
    d.set_provenance('integration_observed', sources)
    d.updated_by = user
    d.full_clean()
    d.save()
    return d


# --- derived customer-wide controls --------------------------------------------------------

def _tri(value):
    return {'yes': True, 'no': False, 'partial': False}.get(value)


def _mfa_good(m):
    return {'enforced': True, 'none': False, 'enrolled_only': False, 'available_only': False}.get(m.mfa)


def _expiry_good(m):
    if m.access_expires_on or m.access_expiration == 'yes':
        return True
    return _tri(m.access_expiration)


def _review_good(m, today):
    if m.last_access_review is None:
        return None
    return today - m.last_access_review <= REVIEW_INTERVAL


def _all_of(*values):
    if any(v is False for v in values):
        return False
    if all(v is True for v in values):
        return True
    return None


# control title -> (method types it covers (None = every type), predicate(method, today) -> True / False / None)
METHOD_RULES = (
    ('Remote access MFA enforced', None, lambda m, t: _mfa_good(m)),
    ('Device trust for remote access', None, lambda m, t: _tri(m.device_trust)),
    ('Geographic restrictions on remote access', None, lambda m, t: _tri(m.geo_restrictions)),
    ('Source restrictions on remote access', None, lambda m, t: _tri(m.source_restrictions)),
    ('Time restrictions on remote access', None, lambda m, t: _tri(m.time_restrictions)),
    ('Approval requirements', None, lambda m, t: _tri(m.approval_required)),
    ('Session logging', None, lambda m, t: _tri(m.session_logging)),
    ('Session recording', None, lambda m, t: _tri(m.session_recording)),
    ('Access expiration', None, lambda m, t: _expiry_good(m)),
    ('Access reviewed', None, _review_good),
    ('Responsible owner assigned', None, lambda m, t: bool(m.responsible_owner_id or m.responsible_owner_name)),
    ('Vendor remote access controlled', ('vendor', 'third_party_support'),
     lambda m, t: _all_of(_tri(m.approval_required), _expiry_good(m), _mfa_good(m))),
    ('Unattended remote access controlled', ('unattended',),
     lambda m, t: _all_of(_mfa_good(m), _tri(m.session_logging))),
    ('Personal device access controlled', ('personal_device',), lambda m, t: _tri(m.device_trust)),
    ('Cloud administrative access controlled', ('cloud_admin',), lambda m, t: _mfa_good(m)),
)


def coverage_state(values):
    """(state, coverage) from per-method answers; None when nothing is known.
    Unknown answers count in the total but never as covered."""
    total = len(values)
    good = sum(1 for v in values if v is True)
    known = sum(1 for v in values if v is not None)
    if not total or not known:
        return None, None
    if good == total:
        return 'enabled_unverified', (good, total)
    if good == 0 and known == total:
        return 'missing', (0, total)
    return 'partially_implemented', (good, total)


def public_rdp_state(methods):
    """The state of "No public Remote Desktop without MFA" from the
    inventory: Failed when a method is confirmed unrestricted public RDP
    without MFA (critical override public_rdp_without_mfa), Unknown when it
    cannot be told, enabled-unverified when every public RDP method is
    restricted or protected by MFA, None without any RDP method."""
    states = [m.public_rdp_state() for m in methods
              if m.is_active and (m.method_type == 'public_rdp'
                                  or (m.external_service_id and m.external_service.app_type == 'rdp'))]
    if not states:
        return None
    if 'failing' in states:
        return C.FAILED
    if 'unknown' in states:
        return C.UNKNOWN
    return C.ENABLED_UNVERIFIED


def _method_sources(methods):
    return [{'type': 'threat_exposure.RemoteAccessMethod', 'id': m.pk, 'label': m.name[:120]} for m in methods[:20]]


def _derived_row_exists(org, control, tag):
    from .models import ControlAssessment
    row = ControlAssessment.objects.filter(organization=org, control=control, scope_key='customer').first()
    return row is not None and (row.detail or {}).get('derived') == tag


def _write(org, title, state, *, tag, user, note, sources, coverage=None, provenance='manual',
           evidence_source='document', observed_at=None, source_connected=None):
    control = control_by_title(CATEGORY, title)
    if control is None:
        return None
    if state is None:
        if not _derived_row_exists(org, control, tag):
            return None
        state, coverage, note = C.UNKNOWN, None, 'The inventory no longer answers this control.'
    return autofill_control(org, control, {'scope_kind': 'customer'}, state=state, tag=tag, provenance=provenance,
                            sources=sources, user=user, note=note, coverage=coverage,
                            evidence_source=evidence_source, observed_at=observed_at,
                            source_connected=source_connected,
                            adapter_key='rmm_software' if provenance == 'integration_observed' else '')


def derive_controls(org, user=None):
    """Re-derive the customer-wide remote access controls from the methods,
    the approved list and the open detections (never over a person's answer).
    Returns {control title: state or None}."""
    from .models import ApprovedRemoteTool, RemoteAccessMethod, RemoteToolDetection
    today = timezone.localdate()
    tag = 'remote_access_inventory'
    methods = [m for m in RemoteAccessMethod.objects.filter(organization=org).select_related('external_service')
               if m.is_active]
    observed = max((m.updated_at for m in methods), default=None)
    sources = _method_sources(methods)
    out = {}

    state = public_rdp_state(methods)
    rdp = [m for m in methods if m.method_type == 'public_rdp']
    out['No public Remote Desktop without MFA'] = state
    _write(org, 'No public Remote Desktop without MFA', state, tag=tag, user=user, sources=sources or [],
           observed_at=observed,
           note={C.FAILED: 'A documented public Remote Desktop method is reachable from the internet without '
                           'source restrictions and without enforced MFA (critical override).',
                 C.UNKNOWN: 'A public Remote Desktop method is documented, but its MFA or source restrictions '
                            'are unknown.',
                 C.ENABLED_UNVERIFIED: f'{len(rdp) or "Every"} public Remote Desktop method(s) documented with '
                                       f'MFA enforced or source restrictions.'}.get(state, ''))

    for title, types, rule in METHOD_RULES:
        subset = [m for m in methods if types is None or m.method_type in types]
        state, coverage = coverage_state([rule(m, today) for m in subset])
        out[title] = state
        _write(org, title, state, tag=tag, user=user, sources=_method_sources(subset), coverage=coverage,
               observed_at=observed,
               note=(f'{coverage[0]} of {coverage[1]} documented remote access methods meet this control.'
                     if coverage else ''))

    connected, last_sync = rmm_source(org)
    detections = list(RemoteToolDetection.objects.filter(organization=org, status__in=OPEN_STATUSES))
    undocumented = [d for d in detections if 'undocumented' in (d.flags or [])]
    if methods:
        state = 'partially_implemented' if undocumented else C.ENABLED_UNVERIFIED
        note = (f'{len(methods)} methods documented; {len(undocumented)} tools in the RMM inventory are not '
                f'documented.' if undocumented else f'{len(methods)} methods documented.')
    else:
        state, note = None, ''
    out['Remote access methods inventoried'] = state
    _write(org, 'Remote access methods inventoried', state, tag=tag, user=user, sources=sources, note=note,
           observed_at=observed)

    approved = ApprovedRemoteTool.objects.filter(organization=org, is_active=True, status='approved')
    has_list = approved.exists()
    list_updated = approved.aggregate(t=Max('updated_at'))['t']
    out['Approved remote access software list'] = C.ENABLED_UNVERIFIED if has_list else None
    _write(org, 'Approved remote access software list', out['Approved remote access software list'], tag=tag,
           user=user, observed_at=list_updated,
           sources=[{'type': 'threat_exposure.ApprovedRemoteTool', 'id': a.pk, 'label': a.name[:120]}
                    for a in approved[:20]],
           note=f'{approved.count()} approved tools on the customer\'s list.' if has_list else '')

    # Detection-based controls: only with RMM software data to read.
    from integrations.models import RMMSoftware
    has_inventory = RMMSoftware.objects.filter(organization=org).exists()
    det_sources = [{'type': 'threat_exposure.RemoteToolDetection', 'id': d.pk, 'label': d.tool_name[:120]}
                   for d in detections[:20]] or [{'type': 'integrations.RMMSoftware', 'id': None,
                                                  'label': 'RMM software inventory'}]
    unauthorized = [d for d in detections if 'unauthorized' in (d.flags or [])]
    if not has_inventory:
        state = None
    elif unauthorized:
        state = C.FAILED
    elif has_list:
        state = C.ENABLED_UNVERIFIED
    else:
        state = None
    out['No unauthorized remote access applications'] = state
    _write(org, 'No unauthorized remote access applications', state, tag='remote_tool_detection', user=user,
           provenance='integration_observed', evidence_source='integration', observed_at=last_sync,
           source_connected=connected, sources=det_sources,
           note=(f'Unauthorized in the RMM inventory: {", ".join(d.tool_name for d in unauthorized[:5])}.'
                 if unauthorized else 'No tool outside the approved list in the RMM inventory.'))
    waste = [d for d in detections if {'redundant', 'abandoned'} & set(d.flags or [])]
    state = (C.FAILED if waste else C.ENABLED_UNVERIFIED) if has_inventory else None
    out['No redundant or abandoned remote access'] = state
    _write(org, 'No redundant or abandoned remote access', state, tag='remote_tool_detection', user=user,
           provenance='integration_observed', evidence_source='integration', observed_at=last_sync,
           source_connected=connected, sources=det_sources,
           note=(f'Redundant or abandoned: {", ".join(d.tool_name for d in waste[:5])}.' if waste
                 else 'No redundant or abandoned remote access tool in the RMM inventory.'))
    from . import recalc
    recalc.request(org, 'remote access inventory changed', user)
    return out


def detection_counts(org):
    from .models import RemoteToolDetection
    qs = RemoteToolDetection.objects.filter(organization=org, status__in=OPEN_STATUSES)
    return {k: qs.filter(classification=k).count() for k in ('unauthorized', 'abandoned', 'redundant',
                                                              'undocumented')}
