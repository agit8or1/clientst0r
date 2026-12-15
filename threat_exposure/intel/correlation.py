"""Threat intelligence correlation (118.25, spec section 17).

119.9 moved this module from threat_exposure/intel.py into the intel/
package unchanged apart from the relative imports and the withdrawn status
(a rejected or withdrawn threat's matches show "withdrawn", manual statuses
kept); threat_exposure.intel re-exports every public name. 119.10 replaces
the correlation body.

Defensive correlation of the local advisory store (models.Advisory) with the
inventory Clientst0r already holds for each customer. No outbound feed is
added (no existing integration downloads advisory data), and nothing is
probed or scanned: only documented and synced records are read.

Inventory read per customer:

* external services (118.5): application name / version and operating
  system / version; documentation, so `source='documentation'`;
* assets: manufacturer + model with the firmware version, and the operating
  system with its version (documentation);
* RMM software inventory (integrations.RMMSoftware) of settled devices:
  vendor, name, version; `source='rmm'` with the row's sync time. A row older
  than RMM_STALE_DAYS or from a connection whose last sync failed is stale:
  stale data never shows "not affected" (requires verification instead) and
  never confirms (potentially affected at most).

Status of a match (section 17):

* confirmed affected   version inside the affected range, vendor confirmed
                       (or the advisory names none) and the data current;
* potentially affected version inside the range but the vendor is not
                       confirmed or the data is stale;
* version unknown      the inventory item records no version;
* patch status unknown the advisory gives neither ranges nor a fixed version;
* not affected         the version is outside the range (current data);
* requires verification stale data outside the range;
* mitigated / remediated / not affected / requires verification / confirmed
  affected recorded by a technician (kept until the detected version changes).

Assets attached to an external service are scored on the service scope, so
an exploited-in-the-wild advisory confirmed on an internet-facing service
triggers the engine's existing `kev_internet_facing` override (the model is
unchanged; the engine decides).

    parse_version(text) -> tuple
    version_affected(version, ranges, fixed) -> True | False | None
    correlate_org(org, now=None) -> {'created', 'updated', 'retired', 'changed'}
    correlate_all(now=None, *, queue=True) -> {org_id: summary}
    engine_matches(org, as_of=None) -> tuple[ThreatIntelMatch]   (inputs.INTEL_SOURCES)
    import_file(upload_name, data, user) -> (created, updated, errors)
    import_vulnerabilities(user=None) -> (created, updated)
    set_manual_status(match, user, status, note)
    raise_finding(match, user) -> Finding
"""
from __future__ import annotations

import csv
import io
import json
import re
from datetime import date, timedelta

from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.utils import timezone

from .. import access, audit
from ..scoring import constants as C
from ..vocab import INTEL_WITHDRAWN

SWITCH = 'threat_intel_enabled'
VIEW_PERM = 'threat_view_details'
MANAGE_PERM = 'threat_manage_findings'
STORE_PERM = 'threat_manage_integrations'
RMM_STALE_DAYS = 7
NEW_ADVISORY_DAYS = 30
MAX_IMPORT_BYTES = 2 * 1024 * 1024
MAX_IMPORT_ROWS = 5000
IMPORT_FIELDS = ('key', 'title', 'vendor', 'product', 'affected_versions', 'fixed_version', 'severity',
                 'exploited', 'published', 'patch_available', 'references', 'description', 'remediation')
AFFECTED = (C.INTEL_CONFIRMED_AFFECTED, C.INTEL_POTENTIALLY_AFFECTED)
# Statuses listed as "affecting the customer" (everything but not affected / remediated).
OPEN_STATUSES = (C.INTEL_CONFIRMED_AFFECTED, C.INTEL_POTENTIALLY_AFFECTED, C.INTEL_VERSION_UNKNOWN,
                 C.INTEL_PATCH_STATUS_UNKNOWN, C.INTEL_REQUIRES_VERIFICATION, C.INTEL_MITIGATED)
STATUS_TONE = {
    C.INTEL_CONFIRMED_AFFECTED: 'danger', C.INTEL_POTENTIALLY_AFFECTED: 'warn', C.INTEL_VERSION_UNKNOWN: 'neutral',
    C.INTEL_PATCH_STATUS_UNKNOWN: 'neutral', C.INTEL_REQUIRES_VERIFICATION: 'neutral', C.INTEL_MITIGATED: 'info',
    C.INTEL_REMEDIATED: 'active', C.INTEL_NOT_AFFECTED: 'active',
    INTEL_WITHDRAWN: 'neutral',  # 119.9: the threat was rejected or withdrawn
}


def enabled():
    return access.feature_enabled(SWITCH)


# --- versions ---------------------------------------------------------------------------------------------------

_TOKEN = re.compile(r'\d+|[a-z]+')
# Operator, then the version. The input is stripped first and the version is
# matched without a lazy `.+?` before `\s*$` (quadratic on long whitespace runs
# in feed data; CodeQL py/polynomial-redos).
_OP = re.compile(r'(<=|>=|==|!=|<|>|=)?\s*(\S(?:.*\S)?)?', re.S)


def parse_version(text):
    """Comparable tuple: numbers rank above words, so 2.0rc1 < 2.0 = 2.0.0."""
    out = []
    for tok in _TOKEN.findall((text or '').lower()):
        out.append((1, int(tok), '') if tok.isdigit() else (0, 0, tok))
    while out and out[-1] == (1, 0, ''):
        out.pop()
    return tuple(out)


def _cmp(a, b):
    n = max(len(a), len(b))
    pad = (1, 0, '')
    a = a + (pad,) * (n - len(a))
    b = b + (pad,) * (n - len(b))
    return (a > b) - (a < b)


def _raw(text):
    return [(1, int(t), '') if t.isdigit() else (0, 0, t) for t in _TOKEN.findall((text or '').lower())]


def _satisfies(version_text, constraint):
    """`version_text` against one constraint; ValueError when unreadable."""
    m = _OP.fullmatch((constraint or '').strip())
    if not m or not m.group(2):
        raise ValueError(constraint)
    op, ver = m.group(1), parse_version(m.group(2))
    if not _raw(m.group(2)):
        raise ValueError(constraint)
    if op is None:  # bare version: that version and its sub-versions
        want = _raw(m.group(2))
        have = _raw(version_text)
        have = have + [(1, 0, '')] * max(0, len(want) - len(have))
        return have[:len(want)] == want
    c = _cmp(parse_version(version_text), ver)
    return {'<': c < 0, '<=': c <= 0, '>': c > 0, '>=': c >= 0, '=': c == 0, '==': c == 0, '!=': c != 0}[op]


def validate_ranges(ranges):
    """ValidationError when a range expression cannot be read."""
    ranges = (ranges or '').strip()
    if not ranges or ranges == '*':
        return
    for part in re.split(r';|\|\|', ranges):
        for c in (x for x in part.split(',') if x.strip()):
            try:
                _satisfies('0', c)
            except ValueError:
                raise ValidationError(f'Cannot read the version constraint "{c.strip()}".')


def version_affected(version, ranges, fixed):
    """True / False, or None when it cannot be told (no version, or the
    advisory gives no version information)."""
    v = parse_version(version)
    ranges = (ranges or '').strip()
    if ranges == '*':
        return True
    if not v:
        return None
    if ranges:
        for part in re.split(r';|\|\|', ranges):
            cons = [c for c in part.split(',') if c.strip()]
            if cons and all(_satisfies(version, c) for c in cons):
                return True
        return False
    if (fixed or '').strip():
        return _cmp(v, parse_version(fixed)) < 0
    return None


# --- matching ---------------------------------------------------------------------------------------------------

def norm(text):
    return ' '.join(re.findall(r'[a-z0-9]+', (text or '').lower()))


def _contains(haystack, needle):
    h, n = norm(haystack), norm(needle)
    return bool(n) and f' {n} ' in f' {h} '


def _vendor_state(advisory, vendor_seen, product_text):
    """'confirmed', 'unconfirmed' (inventory names no vendor, or the advisory
    names none) or 'mismatch'. Only an explicit vendor match is deterministic
    enough to confirm: a product-name match alone never confirms."""
    if not advisory.vendor:
        return 'unspecified'
    if norm(vendor_seen) and (_contains(vendor_seen, advisory.vendor) or _contains(advisory.vendor, vendor_seen)):
        return 'confirmed'
    if _contains(product_text, advisory.vendor):
        return 'confirmed'
    return 'unconfirmed' if not norm(vendor_seen) else 'mismatch'


def evaluate(advisory, item):
    """(status, confidence, evidence) of one inventory item, or None when it
    does not match the advisory's product / vendor."""
    padded = item.get('_norm') or f' {norm(item["product"])} '
    needle = norm(advisory.product)
    if not needle or f' {needle} ' not in padded:
        return None
    vendor = _vendor_state(advisory, item.get('vendor', ''), item['product'])
    if vendor == 'mismatch':
        return None
    stale = item.get('stale', False)
    version = item.get('version', '')
    affected = version_affected(version, advisory.affected_versions, advisory.fixed_version)
    rng = advisory.affected_versions or (f'< {advisory.fixed_version}' if advisory.fixed_version else 'not given')
    bits = [f'{item["label"]}: product "{item["product"]}" matches "{advisory.product}"',
            f'version {version or "not recorded"}', f'affected versions {rng}']
    if vendor == 'unconfirmed':
        bits.append(f'vendor "{advisory.vendor}" not confirmed by the inventory')
    elif vendor == 'unspecified':
        bits.append('the advisory names no vendor, so a name match cannot confirm it')
    if stale:
        bits.append('inventory data is stale or its source is disconnected')
    if affected is None:
        if not (advisory.affected_versions or advisory.fixed_version):
            status, conf = C.INTEL_PATCH_STATUS_UNKNOWN, 'low'
        else:
            status, conf = C.INTEL_VERSION_UNKNOWN, 'low'
    elif affected:
        if vendor == 'confirmed' and not stale:
            status, conf = C.INTEL_CONFIRMED_AFFECTED, 'high'
        else:
            status, conf = C.INTEL_POTENTIALLY_AFFECTED, 'medium' if not stale else 'low'
    else:
        status, conf = ((C.INTEL_REQUIRES_VERIFICATION, 'low') if stale
                        else (C.INTEL_NOT_AFFECTED, 'high' if vendor == 'confirmed' else 'medium'))
    return status, conf, '; '.join(bits) + '.'


def inventory(org, now=None):
    """The customer's inventory items (dicts) from stored records only."""
    from assets.models import Asset
    from integrations.models import RMMSoftware

    from ..models import ExternalService
    now = now or timezone.now()
    items = []
    services = list(ExternalService.objects.filter(organization=org, is_archived=False)
                    .prefetch_related('assets').order_by('pk'))
    asset_service = {}
    for s in services:
        for a in s.assets.all():
            asset_service.setdefault(a.pk, s)
        base = dict(kind='service', service=s, asset=None, software_id=None, vendor='', stale=False,
                    source='documentation', synced_at=s.updated_at, connected=True,
                    scope=f'service:{s.pk}', category=C.EXTERNAL_EXPOSURE)
        product = ' '.join(x for x in (s.name, s.app_type_other) if x)
        items.append(dict(base, key=f'service:{s.pk}:app', label=f'Service {s.name}', product=product,
                          version=s.app_version))
        if s.os_name:
            items.append(dict(base, key=f'service:{s.pk}:os', label=f'Service {s.name} (operating system)',
                              product=s.os_name, version=s.os_version))

    def asset_scope(asset_id):
        svc = asset_service.get(asset_id)
        if svc is not None:
            return f'service:{svc.pk}', C.EXTERNAL_EXPOSURE, svc
        return f'asset:{asset_id}', C.ENDPOINT, None

    org_assets = set()
    for a in Asset.objects.filter(organization=org).order_by('pk').only(
            'pk', 'name', 'manufacturer', 'model', 'os_name', 'os_version', 'firmware_version', 'updated_at'):
        org_assets.add(a.pk)
        scope, cat, svc = asset_scope(a.pk)
        base = dict(kind='asset', service=svc, asset=a, software_id=None, stale=False, source='documentation',
                    synced_at=getattr(a, 'updated_at', None), connected=True, scope=scope, category=cat)
        if a.model or a.manufacturer:
            items.append(dict(base, key=f'asset:{a.pk}:hw', label=f'Asset {a.name}', vendor=a.manufacturer or '',
                              product=' '.join(x for x in (a.manufacturer, a.model) if x),
                              version=a.firmware_version))
        if a.os_name:
            items.append(dict(base, key=f'asset:{a.pk}:os', label=f'Asset {a.name} (operating system)', vendor='',
                              product=a.os_name, version=a.os_version))

    cutoff = now - timedelta(days=RMM_STALE_DAYS)
    sw = (RMMSoftware.objects.filter(device__organization=org, device__ownership_status='resolved')
          .select_related('device', 'connection').order_by('pk'))
    for row in sw.iterator(chunk_size=2000):
        dev = row.device
        # A linked asset counts only when it belongs to the same customer.
        linked = dev.linked_asset_id if dev.linked_asset_id in org_assets else None
        if linked:
            scope, cat, svc = asset_scope(linked)
        else:
            scope, cat, svc = f'rmm-device:{dev.pk}', C.ENDPOINT, None
        conn = row.connection
        failed = bool(conn and (not conn.is_active or (conn.last_sync_status or '').lower()
                                in ('failed', 'error')))
        stale = failed or row.last_synced_at is None or row.last_synced_at < cutoff
        items.append(dict(kind='software', service=svc, asset_id=linked, asset=None, software_id=row.pk,
                          key=f'software:{row.pk}', label=f'{dev.device_name}: {row.name}',
                          vendor=row.vendor or '', product=' '.join(x for x in (row.vendor, row.name) if x),
                          version=row.version, stale=stale, source='rmm', synced_at=row.last_synced_at,
                          connected=not failed, scope=scope, category=cat))
    return items


def _advisories_for(org):
    from django.db.models import Q

    from ..models import Advisory
    return list(Advisory.objects.filter(is_active=True).filter(Q(organization__isnull=True) | Q(organization=org))
                .select_related('threat').order_by('pk'))


def _threat_withdrawn(adv):
    """119.9: True when the advisory's threat is rejected or withdrawn."""
    t = adv.threat if adv.threat_id else None
    return bool(t is not None and (t.rejected or t.withdrawn))


def correlate_org(org, now=None):
    """Re-derive the customer's matches. Returns counts and whether anything
    that the engine reads changed."""
    from ..models import AdvisoryMatch
    now = now or timezone.now()
    advisories = _advisories_for(org)
    items = inventory(org, now) if advisories else []
    for item in items:
        item['_norm'] = f' {norm(item["product"])} '
    # 119.2: matches are keyed by threat (two advisories of one CVE never double-count); the first
    # advisory of a threat that matches an item produces it (119.10 picks the strongest).
    existing = {(m.threat_id, m.match_key): m for m in AdvisoryMatch.objects.filter(organization=org)}
    seen = set()
    created = updated = retired = 0
    changed = False
    with transaction.atomic():
        for adv in advisories:
            if adv.threat_id is None:  # 119.2: every advisory belongs to a threat
                adv.save(update_fields=['threat'])
            # 119.9: a withdrawn or rejected source record of a live threat no longer produces
            # matches; on a rejected / withdrawn threat every match shows "withdrawn".
            gone = _threat_withdrawn(adv)
            if adv.status in ('rejected', 'withdrawn') and not gone:
                continue
            needle = f' {norm(adv.product)} '
            for item in items:
                if needle not in item['_norm']:
                    continue
                res = evaluate(adv, item)
                if res is None:
                    continue
                status, conf, evidence = res
                if gone:
                    status, evidence = INTEL_WITHDRAWN, f'{evidence} The threat was rejected or withdrawn.'
                key = (adv.threat_id, item['key'][:80])
                if key in seen:
                    continue
                seen.add(key)
                version = (item.get('version') or '')[:120]
                fields = dict(
                    inventory_kind=item['kind'], external_service=item.get('service'),
                    asset_id=(item['asset'].pk if item.get('asset') is not None else item.get('asset_id')),
                    rmm_software_id=item.get('software_id'), inventory_label=item['label'][:300],
                    vendor_seen=(item.get('vendor') or '')[:200], product_seen=item['product'][:300],
                    detected_version=version, scope_id=item['scope'], category=item['category'],
                    computed_status=status, confidence=conf, evidence=evidence[:2000], source=item['source'],
                    source_synced_at=item.get('synced_at'), source_connected=item.get('connected', True),
                    last_correlated_at=now, is_current=True)
                m = existing.get(key)
                if m is None:
                    m = AdvisoryMatch(organization=org, advisory=adv, threat_id=adv.threat_id,
                                      match_key=item['key'][:80], **fields)
                    m.status = status
                    m.save()
                    created += 1
                    changed = True
                    continue
                before = (m.status, m.scope_id, m.is_current, m.category)
                if m.manual_status and m.manual_version != version:
                    m.manual_status, m.manual_note = '', f'{m.manual_note} (cleared: version changed)'.strip()[:2000]
                for k, v in fields.items():
                    setattr(m, k, v)
                m.advisory_id = adv.pk  # 119.2: the advisory that produced the threat's match
                # 119.9: withdrawn wins over a recorded status (which is kept in manual_*).
                m.status = status if status == INTEL_WITHDRAWN else (m.manual_status or status)
                m.save()
                updated += 1
                if before != (m.status, m.scope_id, m.is_current, m.category):
                    changed = True
        for key, m in existing.items():
            if key not in seen and m.is_current:
                AdvisoryMatch.objects.filter(pk=m.pk).update(is_current=False, last_correlated_at=now)
                retired += 1
                changed = True
    return {'created': created, 'updated': updated, 'retired': retired, 'changed': changed}


def customers_to_correlate():
    """Customers with inventory or earlier matches (active organizations)."""
    from core.models import Organization
    return Organization.objects.filter(is_active=True).order_by('pk')


def correlate_all(now=None, *, queue=True):
    """Correlate every customer; queue a background recalculation for each
    whose matches changed (never inline: this runs in the scheduler)."""
    from .. import recalc
    out = {}
    for org in customers_to_correlate():
        summary = correlate_org(org, now)
        out[org.pk] = summary
        if summary['changed'] and queue:
            recalc.request(org, reason='threat intelligence matches changed', inline=False)
    return out


# --- engine input -----------------------------------------------------------------------------------------------

def engine_matches(org, as_of=None):
    """ThreatIntelMatch tuples for the engine (inputs.INTEL_SOURCES), in a
    stable order. Nothing while the module or the switch is off. Not-affected
    matches carry no signal and are left out."""
    if not enabled():
        return ()
    from ..models import AdvisoryMatch
    from ..scoring import ThreatIntelMatch
    rows = (AdvisoryMatch.objects.filter(organization=org, is_current=True, advisory__is_active=True)
            .exclude(status__in=(C.INTEL_NOT_AFFECTED, INTEL_WITHDRAWN))  # 119.9: withdrawn carries no signal
            .select_related('advisory').order_by('pk'))
    out = []
    for m in rows:
        adv = m.advisory
        out.append(ThreatIntelMatch(
            match_id=f'advisory-match:{m.pk}', advisory_id=adv.key, scope_id=m.scope_id or None, status=m.status,
            known_exploited=adv.exploited, severity=adv.severity, category=m.category,
            title=f'{adv.key}: {adv.title}'[:255], dedup_key=m.engine_key, evidence=m.evidence[:500],
            remediation=(adv.remediation or (f'Update to {adv.fixed_version} or later.' if adv.fixed_version
                                             else ''))[:500]))
    return tuple(out)


# --- technician actions -----------------------------------------------------------------------------------------

def _require(user, org, perm):
    if user is None or not access.has_perm(user, org, perm):
        raise PermissionDenied(f'This needs {perm}.')


def set_manual_status(match, user, status, note=''):
    from ..models.intel import MANUAL_STATUSES
    _require(user, match.organization, MANAGE_PERM)
    if status not in MANUAL_STATUSES:
        raise ValidationError('Choose a status a technician may record.')
    if status in (C.INTEL_MITIGATED, C.INTEL_REMEDIATED, C.INTEL_NOT_AFFECTED) and not (note or '').strip():
        raise ValidationError('Record why (the mitigation, the patch or the evidence).')
    before = match.status
    match.manual_status = status
    match.manual_note = (note or '').strip()[:2000]
    match.manual_version = match.detected_version
    match.manual_by = user
    match.manual_at = timezone.now()
    match.status = status
    match.updated_by = user
    match.save()
    audit.record(user, 'update', match, f'Advisory match {match} set to {status}', event='threat_intel_status',
                 changes={'status': {'from': before, 'to': status}}, extra={'note': match.manual_note[:500]})
    from .. import recalc
    recalc.request(match.organization, reason='threat intelligence status recorded', user=user)
    return match


def clear_manual_status(match, user):
    _require(user, match.organization, MANAGE_PERM)
    before = match.status
    match.manual_status = ''
    match.status = match.computed_status
    match.updated_by = user
    match.save()
    audit.record(user, 'update', match, f'Advisory match {match}: recorded status cleared',
                 event='threat_intel_status', changes={'status': {'from': before, 'to': match.status}})
    from .. import recalc
    recalc.request(match.organization, reason='threat intelligence status cleared', user=user)
    return match


def raise_finding(match, user):
    """A finding for the match (one per engine key; reused when it exists), so
    the finding lifecycle gives it a technician, a due date, a ticket and
    verification. It shares the match's dedup key, so the engine counts the
    condition once."""
    from ..models import Finding
    _require(user, match.organization, MANAGE_PERM)
    adv = match.advisory
    with transaction.atomic():
        f = Finding.objects.filter(organization=match.organization, dedup_key=match.engine_key).first()
        created = f is None
        if created:
            f = Finding(organization=match.organization, dedup_key=match.engine_key, origin='manual',
                        detection_source='threat_intel', created_by=user)
        f.title = f'{adv.key}: {adv.title}'[:255]
        f.category = match.category
        f.severity = adv.severity
        f.external_service = match.external_service
        f.evidence = match.evidence[:4000]
        f.recommended_remediation = adv.remediation or (f'Update to {adv.fixed_version} or later.'
                                                         if adv.fixed_version else '')
        f.source_ref = f'advisory-match:{match.pk}'
        f.description = adv.description[:4000]
        f.updated_by = user
        f.save()
        if match.asset_id:
            f.affected_assets.add(match.asset_id)
        AdvisoryMatch_update(match, f)
        audit.record(user, 'create' if created else 'update', f,
                     f'Finding {"raised" if created else "updated"} from advisory {adv.key}',
                     event='threat_intel_finding', extra={'match_id': match.pk})
    from .. import recalc
    recalc.request(match.organization, reason='finding raised from threat intelligence', user=user)
    return f


def AdvisoryMatch_update(match, finding):  # noqa: N802 - small helper kept next to its caller
    from ..models import AdvisoryMatch
    AdvisoryMatch.objects.filter(organization=match.organization, advisory=match.advisory,
                                 scope_id=match.scope_id).update(finding=finding)
    match.finding = finding


# --- advisory store ---------------------------------------------------------------------------------------------

def clean_references(value):
    if isinstance(value, str):
        value = re.split(r'[\s;]+', value)
    out = []
    for v in value or ():
        v = str(v).strip()
        if v and re.match(r'^https?://[^\s<>"]+$', v, re.I) and len(v) <= 500:
            out.append(v)
    return out[:20]


def _bool(v):
    if isinstance(v, bool):
        return v
    return str(v or '').strip().lower() in ('1', 'true', 'yes', 'y', 'x')


def _date(v, field):
    if v in (None, ''):
        return None
    if isinstance(v, date):
        return v
    try:
        return date.fromisoformat(str(v).strip()[:10])
    except ValueError:
        raise ValidationError(f'{field}: use YYYY-MM-DD.')


def _row_values(row):
    from ..models.intel import ADVISORY_SEVERITIES
    key = str(row.get('key') or '').strip()[:80]
    product = str(row.get('product') or '').strip()[:200]
    if not key:
        raise ValidationError('key is required.')
    if not product:
        raise ValidationError('product is required.')
    sev = str(row.get('severity') or 'high').strip().lower()
    if sev not in dict(ADVISORY_SEVERITIES):
        raise ValidationError(f'severity must be one of {", ".join(dict(ADVISORY_SEVERITIES))}.')
    ranges = str(row.get('affected_versions') or '').strip()[:300]
    validate_ranges(ranges)
    return key, dict(
        title=(str(row.get('title') or '').strip() or key)[:300], vendor=str(row.get('vendor') or '').strip()[:120],
        product=product, affected_versions=ranges, fixed_version=str(row.get('fixed_version') or '').strip()[:80],
        severity=sev, exploited=_bool(row.get('exploited')), published_on=_date(row.get('published'), 'published'),
        patch_available_on=_date(row.get('patch_available'), 'patch_available'),
        references=clean_references(row.get('references')), description=str(row.get('description') or '')[:10000],
        remediation=str(row.get('remediation') or '')[:4000])


def parse_import(name, data):
    """Rows (dicts) from CSV or JSON bytes. ValidationError on a bad file."""
    if len(data) > MAX_IMPORT_BYTES:
        raise ValidationError('The file is larger than 2 MB.')
    try:
        text = data.decode('utf-8-sig')
    except UnicodeDecodeError:
        raise ValidationError('The file must be UTF-8 text.')
    if (name or '').lower().endswith('.json') or text.lstrip()[:1] in ('[', '{'):
        try:
            doc = json.loads(text)
        except ValueError:
            raise ValidationError('The JSON file cannot be read.')
        rows = doc.get('advisories') if isinstance(doc, dict) else doc
        if not isinstance(rows, list) or not all(isinstance(r, dict) for r in rows):
            raise ValidationError('JSON must be a list of advisories or {"advisories": [...]}.')
    else:
        reader = csv.DictReader(io.StringIO(text))
        if not reader.fieldnames or 'key' not in reader.fieldnames or 'product' not in reader.fieldnames:
            raise ValidationError('The CSV needs a header row with at least "key" and "product".')
        rows = list(reader)
    if len(rows) > MAX_IMPORT_ROWS:
        raise ValidationError(f'At most {MAX_IMPORT_ROWS} advisories per file.')
    return rows


def import_file(name, data, user):
    """Create or update advisories by key. Invalid rows are skipped and
    reported; valid rows are saved. Audited."""
    from ..models import Advisory
    rows = parse_import(name, data)
    created = updated = 0
    errors = []
    with transaction.atomic():
        for i, row in enumerate(rows, start=1):
            try:
                key, values = _row_values(row)
            except ValidationError as exc:
                errors.append(f'Row {i}: {" ".join(exc.messages)}')
                continue
            obj = Advisory.objects.filter(key=key, intel_source__isnull=True).first()  # 119.2: local keys
            if obj is None:
                Advisory.objects.create(key=key, source='import', created_by=user, updated_by=user, **values)
                created += 1
            else:
                for k, v in values.items():
                    setattr(obj, k, v)
                obj.updated_by = user
                obj.save()
                updated += 1
        audit.record(user, 'create', Advisory(key='import'), f'Advisories imported from {name}: {created} new, '
                     f'{updated} updated, {len(errors)} skipped', event='threat_intel_import',
                     organization=None, extra={'file': (name or '')[:200], 'errors': errors[:20]})
    return created, updated, errors


SEVERITY_FROM_VULN = {'critical': C.SEVERITY_CRITICAL, 'high': C.SEVERITY_HIGH, 'medium': C.SEVERITY_MEDIUM,
                      'low': C.SEVERITY_LOW}


def import_vulnerabilities(user=None):
    """Copy the asset vulnerability records (assets.Vulnerability, the CVE
    store Clientst0r already has) into the advisory store, keyed by source
    record. Their exploited flag is not known there, so it stays as recorded
    in the store (False for new rows)."""
    from assets.models import Vulnerability

    from ..models import Advisory
    created = updated = 0
    for v in Vulnerability.objects.all().order_by('pk'):
        if not (v.affected_pattern or '').strip():
            continue
        values = dict(title=v.title[:300], description=v.description or '', product=v.affected_pattern[:200],
                      fixed_version=(v.fixed_version or '')[:80],
                      severity=SEVERITY_FROM_VULN.get(v.severity, C.SEVERITY_MEDIUM), published_on=v.published_at,
                      organization_id=v.organization_id, is_active=v.is_active)
        obj = Advisory.objects.filter(source='assets_vulnerability', source_ref=str(v.pk)).first()
        if obj is None:
            key = (v.cve_id or f'VULN-{v.pk}').strip()[:80]
            if Advisory.objects.filter(key=key, intel_source__isnull=True).exists():  # 119.2: local keys
                key = f'{key}-v{v.pk}'[:80]
            Advisory.objects.create(key=key, source='assets_vulnerability', source_ref=str(v.pk),
                                    created_by=user, updated_by=user, **values)
            created += 1
        else:
            changed = any(getattr(obj, k) != val for k, val in values.items())
            if changed:
                for k, val in values.items():
                    setattr(obj, k, val)
                obj.updated_by = user
                obj.save()
                updated += 1
    return created, updated


# --- reads for pages and the dashboard --------------------------------------------------------------------------

def new_advisory_matches(now=None):
    """Current affected matches of advisories published (or, undated, first
    matched) in the last NEW_ADVISORY_DAYS days. Empty while the switch is off."""
    from django.db.models import Q

    from ..models import AdvisoryMatch
    if not enabled():
        return AdvisoryMatch.objects.none()
    now = now or timezone.now()
    since = now - timedelta(days=NEW_ADVISORY_DAYS)
    return AdvisoryMatch.objects.filter(is_current=True, advisory__is_active=True, status__in=AFFECTED).filter(
        Q(advisory__published_on__gte=since.date())
        | Q(advisory__published_on__isnull=True, first_seen_at__gte=since))
