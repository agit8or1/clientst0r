"""The advisory store's ingest API (119.9, spec sections 8, 9 and 24).

Every feed (119.6 core feeds, 119.7 ecosystem and vendor feeds, 119.8
non-CVE threats, 119.20 / 119.21 connectors) hands its normalized records
(feeds.base.FeedRecord) to one function:

    ingest(source, records, *, fetch_run=None, now=None, batch_size=500) -> IngestResult

* **Idempotent** per (intel_source, source_advisory_id): replaying a feed
  changes nothing but `last_seen_at`.
* **One Advisory per source record**, with its AdvisoryAffected rows (one per
  product) and an AdvisoryRevision for each material change (intel.revisions).
* **Grouped under threats**: one Threat per CVE id. An advisory naming several
  CVEs is linked to every one of their threats (`Advisory.threats`; its
  `threat` is the first CVE). An advisory with no CVE joins the threat of an
  advisory it names as an alias (dedup across sources), else gets its own
  `TI-<uuid>` threat; when a CVE is assigned later, that threat is renamed to
  the CVE, or merged into the CVE's existing threat (intel.merge.merge_threat).
* **Merged per threat** (intel.merge.recompute_threats): effective fields with
  provenance; precedence documented there.
* **Batched** (spec 24): records are processed in batches, each in its own
  transaction, with a bounded number of queries per batch (prefetch of the
  batch's advisories, threats and alias candidates; bulk create and update).
  A failing batch is rolled back and the run stops there: earlier batches stay
  committed, `IngestResult.committed` says how many records are in, and the
  caller resumes from its checkpoint. A record that cannot be read is counted
  as failed and skipped; it never stops the batch.
* **Material change hook**: the ids of threats whose effective data changed
  are returned (`IngestResult.changed_threat_ids`) and announced after each
  committed batch through the `material_change` signal and every function
  registered with `on_material_change`, so 119.10 / 119.12 can re-correlate.
  This module never correlates.

Record payloads (`FeedRecord.payload`; unknown keys are ignored):

kind "advisory"
    cve_ids (list) or cve (str); aliases (list of other ids); title;
    description; remediation; vendor; product (default: first affected);
    severity (critical / high / medium / low); cvss_score; cvss_version;
    cvss_vector; exploited (bool); status (published / revised / rejected /
    withdrawn); revision; published_at; modified_at; references (http(s));
    kev_listed, kev_date_added, kev_due_date, kev_ransomware, epss_probability,
    epss_percentile, epss_date, exploitation_status, exploitation_at,
    patch_available, ssvc_automatable (yes / no), ssvc_technical_impact
    (partial / total), cwe_ids (the source's threat facts, kept in
    Advisory.signals);
    affected: [{vendor, product, cpe, purl, version_ranges: [{scheme,
    introduced, fixed, last_affected, limit}], fixed_versions, components,
    configurations, platform}].
kind "threat_signal"
    cve plus the threat facts above (a KEV or EPSS entry). Stored as the
    source's advisory row for that CVE (no product, so it never matches
    inventory by itself). A signal for a CVE no advisory describes creates its
    threat only when it raises the known-exploited flag (a KEV listing); score
    only signals for unknown CVEs are skipped (counted in `skipped`).

Other kinds (news, lifecycle, supersedence) belong to other stores and are
counted in `skipped`.
"""
from __future__ import annotations

import re
import uuid
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation
from typing import Iterable

from django.db import transaction
from django.dispatch import Signal
from django.utils import timezone

from . import revisions
from .merge import _parse_date, _parse_dt, merge_threat, recompute_threats

CVE_RE = re.compile(r'^CVE-\d{4}-\d{4,}$')
STATUSES = ('published', 'revised', 'rejected', 'withdrawn')
SEVERITIES = ('critical', 'high', 'medium', 'low')
SIGNAL_KEYS = ('kev_listed', 'kev_date_added', 'kev_due_date', 'kev_ransomware', 'epss_probability',
               'epss_percentile', 'epss_date', 'exploitation_status', 'exploitation_at', 'patch_available')
EXPLOITATION = ('unknown', 'none', 'poc', 'active', 'widespread')
SSVC_AUTOMATABLE = ('yes', 'no')
SSVC_TECHNICAL_IMPACT = ('partial', 'total')
ADVISORY_FIELDS = ('key', 'title', 'description', 'vendor', 'product', 'affected_versions', 'fixed_version',
                   'severity', 'exploited', 'published_on', 'patch_available_on', 'references', 'remediation',
                   'revision', 'status', 'cve_ids', 'cvss_score', 'cvss_version', 'cvss_vector', 'published_at',
                   'modified_at', 'raw_ref', 'aliases', 'signals', 'mitigations')
MAX_ERRORS = 50

# Sent after each committed batch: sender=the IntelSource, threat_ids=frozenset of materially changed threats.
material_change = Signal()
_HOOKS = []


def on_material_change(func):
    """Register `func(threat_ids, source)` to run after each committed batch
    whose threats changed materially (119.10 / 119.12 queue re-correlation).
    Usable as a decorator; registering twice is a no-op."""
    if func not in _HOOKS:
        _HOOKS.append(func)
    return func


def _notify(source, ids):
    if not ids:
        return
    ids = frozenset(ids)
    material_change.send(sender=source.__class__, source=source, threat_ids=ids)
    for hook in list(_HOOKS):
        hook(ids, source)


def changed_threat_ids_since(when):
    """Ids of threats whose effective data changed materially at or after
    `when` (the reconciliation path for missed hooks)."""
    from ..models import Threat
    return set(Threat.objects.filter(last_material_change_at__gte=when).values_list('pk', flat=True))


@dataclass
class IngestResult:
    records_in: int = 0
    new: int = 0
    updated: int = 0          # stored values changed (material or not)
    revised: int = 0          # material changes (AdvisoryRevision written)
    unchanged: int = 0        # only last seen moved
    failed: int = 0           # unreadable records, skipped
    skipped: int = 0          # other record kinds, or score-only signals for unknown CVEs
    committed: int = 0        # records (of records_in) inside committed batches
    batches: int = 0
    ok: bool = True
    error: str = ''           # the batch failure that stopped the run (redacted)
    errors: list = field(default_factory=list)
    changed_threat_ids: set = field(default_factory=set)
    merged_threats: list = field(default_factory=list)  # [(from canonical key, to canonical key)]

    def as_counts(self):
        return {'records_in': self.records_in, 'records_new': self.new, 'records_updated': self.updated,
                'records_failed': self.failed}


class RecordError(ValueError):
    pass


# --- normalization ----------------------------------------------------------------------------------------------

def _text(v, limit):
    return ' '.join(str(v or '').split())[:limit] if limit < 1000 else str(v or '').strip()[:limit]


def _cves(payload):
    raw = list(payload.get('cve_ids') or ())
    if payload.get('cve'):
        raw.insert(0, payload['cve'])
    out = []
    for c in raw:
        c = str(c or '').strip().upper()
        if CVE_RE.match(c) and c not in out:
            out.append(c)
    return out[:200]


def _decimal(v, field_name, hi):
    if v in (None, ''):
        return None
    try:
        d = Decimal(str(v)).quantize(Decimal('0.1'))
    except (InvalidOperation, ValueError):
        raise RecordError(f'{field_name} is not a number')
    if d < 0 or d > hi:
        raise RecordError(f'{field_name} out of range')
    return d


def _float01(v, field_name):
    if v in (None, ''):
        return None
    try:
        f = float(v)
    except (TypeError, ValueError):
        raise RecordError(f'{field_name} is not a number')
    if not 0 <= f <= 1:
        raise RecordError(f'{field_name} must be between 0 and 1')
    return round(f, 6)


def _bool_or_none(v):
    if v is None or v == '':
        return None
    if isinstance(v, bool):
        return v
    return str(v).strip().lower() in ('1', 'true', 'yes', 'y')


def _range_text(ranges, fixed_versions):
    """118.25 range string of the structured ranges (validated so the 118.25
    correlation never meets an unreadable constraint)."""
    from .correlation import validate_ranges
    parts = []
    for r in ranges:
        cons = []
        if r.get('introduced') and r['introduced'] not in ('0', '*'):
            cons.append(f">={r['introduced']}")
        if r.get('fixed'):
            cons.append(f"<{r['fixed']}")
        elif r.get('last_affected'):
            cons.append(f"<={r['last_affected']}")
        elif r.get('limit') and r['limit'] != '*':
            cons.append(f"<{r['limit']}")
        if cons:
            parts.append(', '.join(cons))
        elif r.get('introduced') in ('0', '*'):
            parts = ['*']
            break
    text = '; '.join(parts)[:300]
    if not text and fixed_versions:
        return ''
    try:
        validate_ranges(text)
    except Exception:  # noqa: BLE001 - an unreadable range is left to the structured rows
        return ''
    return text


def _affected(payload):
    out = []
    for a in (payload.get('affected') or ())[:500]:
        if not isinstance(a, dict):
            continue
        ranges = []
        for r in (a.get('version_ranges') or ())[:50]:
            if isinstance(r, dict):
                ranges.append({k: _text(r.get(k), 80) for k in ('scheme', 'introduced', 'fixed', 'last_affected',
                                                                 'limit') if r.get(k) not in (None, '')})
        out.append({
            'vendor': _text(a.get('vendor'), 200), 'product': _text(a.get('product'), 300),
            'cpe': _text(a.get('cpe'), 500), 'purl': _text(a.get('purl'), 500), 'version_ranges': ranges,
            'fixed_versions': [_text(v, 80) for v in (a.get('fixed_versions') or ())[:50] if str(v or '').strip()],
            'components': [_text(v, 200) for v in (a.get('components') or ())[:50] if str(v or '').strip()],
            'configurations': [_text(v, 300) for v in (a.get('configurations') or ())[:50] if str(v or '').strip()],
            'platform': _text(a.get('platform'), 120),
        })
        # 119.9: applicable security updates (KB / vendor ids); only present when the source gives them, so the
        # canonical form (and the content hash) of records without them is unchanged.
        ups = [_text(v, 80) for v in (a.get('security_updates') or payload.get('security_updates') or ())[:50]
               if str(v or '').strip()]
        if ups:
            out[-1]['security_updates'] = ups
    return out


def _signals(payload):
    sig = {}
    if 'kev_listed' in payload:
        sig['kev_listed'] = bool(_bool_or_none(payload.get('kev_listed')))
    for k in ('kev_date_added', 'kev_due_date', 'epss_date'):
        d = _parse_date(payload.get(k))
        if d:
            sig[k] = d.isoformat()
    rw = str(payload.get('kev_ransomware') or '').strip().lower()
    if rw in ('known', 'unknown'):
        sig['kev_ransomware'] = rw
    for k in ('epss_probability', 'epss_percentile'):
        f = _float01(payload.get(k), k)
        if f is not None:
            sig[k] = f
    st = str(payload.get('exploitation_status') or '').strip().lower()
    if st in EXPLOITATION:
        sig['exploitation_status'] = st
    at = _parse_dt(payload.get('exploitation_at'))
    if at:
        sig['exploitation_at'] = at.isoformat()
    pa = _bool_or_none(payload.get('patch_available'))
    if pa is not None:
        sig['patch_available'] = pa
    # 119.6: SSVC decision points (CISA ADP) and CWE ids; present only when the source states them, so the
    # content hash of records without them is unchanged.
    auto = str(payload.get('ssvc_automatable') or '').strip().lower()
    if auto in SSVC_AUTOMATABLE:
        sig['ssvc_automatable'] = auto
    impact = str(payload.get('ssvc_technical_impact') or '').strip().lower()
    if impact in SSVC_TECHNICAL_IMPACT:
        sig['ssvc_technical_impact'] = impact
    if payload.get('cwe_ids'):
        from ..feeds.advisory_parse import cwe_list
        cwes = cwe_list(payload.get('cwe_ids') if isinstance(payload.get('cwe_ids'), (list, tuple))
                        else [payload.get('cwe_ids')])
        if cwes:
            sig['cwe_ids'] = cwes
    return sig


def _references(v):
    from .correlation import clean_references
    return clean_references(v or [])


@dataclass
class _Rec:
    sid: str
    kind: str
    values: dict
    affected: list
    material: dict
    hash: str
    cves: list
    ids: list   # every identifier naming this advisory (for alias dedup)


def normalize(record):
    """A FeedRecord -> _Rec, or RecordError."""
    p = record.payload or {}
    sid = _text(record.source_record_id, 200)
    cves = _cves(p)
    if record.kind == 'threat_signal' and not cves:
        raise RecordError('a threat signal needs a CVE id')
    affected = _affected(p) if record.kind == 'advisory' else []
    signals = _signals(p)
    first = affected[0] if affected else {}
    sev = str(p.get('severity') or '').strip().lower()
    cvss = _decimal(p.get('cvss_score'), 'cvss_score', 10)
    status = str(p.get('status') or 'published').strip().lower()
    if status not in STATUSES:
        raise RecordError(f'unknown status {status!r}')
    key = (cves[0] if cves else sid)[:160]
    fixed = (first.get('fixed_versions') or [''])[0] if first else ''
    if not fixed and first:
        fixed = next((r.get('fixed', '') for r in first.get('version_ranges', ()) if r.get('fixed')), '')
    published = _parse_dt(p.get('published_at'))
    raw_ref = str(record.raw_ref or '')[:1000]
    if raw_ref and not re.match(r'^https?://', raw_ref, re.I):
        raw_ref = ''
    aliases = [_text(a, 200) for a in (p.get('aliases') or ())[:100] if str(a or '').strip()]
    values = {
        'key': key,
        'title': (_text(p.get('title'), 300) or key)[:300],
        'description': _text(p.get('description'), 10000),
        'vendor': _text(p.get('vendor') or first.get('vendor'), 120),
        'product': _text(p.get('product') or first.get('product'), 200),
        'affected_versions': _range_text(first.get('version_ranges', ()), first.get('fixed_versions')) if first
        else '',
        'fixed_version': _text(fixed, 80),
        'severity': sev if sev in SEVERITIES else revisions.severity_band('', cvss),
        'exploited': bool(_bool_or_none(p.get('exploited'))),
        'published_on': published.date() if published else None,
        'patch_available_on': None,
        'references': _references(p.get('references')),
        'remediation': _text(p.get('remediation'), 4000),
        'revision': _text(p.get('revision'), 40),
        'status': status,
        'cve_ids': cves,
        'cvss_score': cvss,
        'cvss_version': _text(p.get('cvss_version'), 8) if cvss is not None else '',
        'cvss_vector': _text(p.get('cvss_vector'), 200) if cvss is not None else '',
        'published_at': published,
        'modified_at': _parse_dt(p.get('modified_at')),
        'raw_ref': raw_ref,
        'aliases': aliases,
        'signals': signals,
        # 119.9: the vendor's recommended mitigations (text list; not material: context, never a remediation).
        'mitigations': [_text(m, 1000) for m in (p.get('mitigations') or ())[:20] if str(m or '').strip()],
    }
    material = revisions.material_state(values, affected, signals)
    ids = [i for i in [sid] + aliases if i]
    return _Rec(sid=sid, kind=record.kind, values=values, affected=affected, material=material,
                hash=revisions.content_hash(values, affected, signals), cves=cves, ids=ids)


# --- the batch --------------------------------------------------------------------------------------------------

def _affected_rows(advisory_id, affected):
    from ..models import AdvisoryAffected
    return [AdvisoryAffected(advisory_id=advisory_id, vendor_text=a['vendor'], product_text=a['product'],
                             cpe=a['cpe'], purl=a['purl'], version_ranges=a['version_ranges'],
                             fixed_versions=a['fixed_versions'], affected_components=a['components'],
                             configuration_prerequisites=a['configurations'], platform=a['platform'],
                             security_updates=a.get('security_updates', []),
                             match_key=_affected_match_key(a['vendor'], a['product']))
            for a in affected]


def _affected_match_key(vendor, product):
    from .affected import match_key
    return match_key(vendor, product)


# 117.136: the steps of _process_batch, moved out of it unchanged.

def _skip_undescribed_signals(recs, existing, threats, result):
    # Score-only signals for CVEs nobody describes are skipped (no threat per EPSS row).
    for sid in list(recs):
        r = recs[sid]
        if r.kind == 'threat_signal' and sid not in existing and not any(c in threats for c in r.cves) \
                and not r.values['signals'].get('kev_listed'):
            del recs[sid]
            result.skipped += 1


def _assign_cves(recs, existing, threats, now, result, touched, revised_threats):
    # CVE assigned to an advisory that had none: rename its TI threat, or merge it into the CVE threat.
    for sid, r in recs.items():
        adv = existing.get(sid)
        if adv is None or not r.cves or adv.threat_id is None or CVE_RE.match(adv.threat.canonical_key):
            continue
        ti, key = adv.threat, r.cves[0]
        target = threats.get(key)
        if target is None:
            ti.canonical_key = key
            ti.kind = 'vulnerability'
            ti.last_material_change_at = now
            ti.save(update_fields=['canonical_key', 'kind', 'last_material_change_at', 'updated_at'])
            threats[key] = ti
            result.merged_threats.append((f'TI:{ti.pk}', key))
        else:
            merge_threat(ti, target, now)
            result.merged_threats.append((f'TI:{ti.pk}', key))
            touched.add(ti.pk)
        adv.threat = threats[key]
        adv.threat_id = threats[key].pk
        revised_threats.add(threats[key].pk)


def _create_missing_cve_threats(recs, threats, all_cves):
    from ..models import Threat
    # Missing CVE threats (bulk, then one re-read for their ids).
    missing = [c for c in all_cves if c not in threats and any(c in r.cves for r in recs.values())]
    if missing:
        Threat.objects.bulk_create([Threat(canonical_key=c, kind='vulnerability') for c in missing],
                                   ignore_conflicts=True, batch_size=500)
        threats.update({t.canonical_key: t for t in Threat.objects.filter(canonical_key__in=missing)})


def _stored_alias_threats(no_cve_new, alias_threat):
    """Threats of stored advisories that the batch's records name as an alias."""
    from django.db.models import Q
    from ..models import Advisory
    names = {i for r in no_cve_new for i in r.ids} | {i.upper() for r in no_cve_new for i in r.ids}
    for sid_, key_, tid in (Advisory.objects.filter(Q(source_advisory_id__in=names) | Q(key__in=names))
                            .exclude(threat__isnull=True).values_list('source_advisory_id', 'key', 'threat_id')):
        for n in (sid_, key_):
            if n:
                alias_threat.setdefault(n.upper(), tid)


def _resolve_no_cve_threats(recs, existing):
    """Sets r.values['_threat'] (a threat pk) on every new record without a CVE."""
    # No-CVE advisories: an alias naming another stored advisory joins its threat (dedup across sources).
    no_cve_new = [r for sid, r in recs.items() if not r.cves and sid not in existing]
    alias_threat = {}
    if no_cve_new:
        _stored_alias_threats(no_cve_new, alias_threat)
        fresh = _join_alias_threats(no_cve_new, alias_threat)
        if fresh:
            _save_fresh_threats(no_cve_new, fresh)


def _join_alias_threats(no_cve_new, alias_threat):
    """Each record joins the threat one of its ids names, or a new unsaved threat (returned)."""
    from ..models import Threat
    fresh = []
    for r in no_cve_new:
        tid = next((alias_threat[i.upper()] for i in r.ids if i.upper() in alias_threat), None)
        if tid is None:
            t = Threat(canonical_key=f'TI-{uuid.uuid4()}', kind='vulnerability')
            fresh.append(t)
            tid = t
        for i in r.ids:  # later records of the same batch naming it join it too
            alias_threat.setdefault(i.upper(), tid)
        r.values['_threat'] = tid
    return fresh


def _save_fresh_threats(no_cve_new, fresh):
    """Creates the batch's new threats and replaces the unsaved objects in r.values['_threat'] by their pks."""
    from ..models import Threat
    Threat.objects.bulk_create(fresh, batch_size=500)
    keyed = {t.canonical_key: t.pk for t in
             Threat.objects.filter(canonical_key__in=[t.canonical_key for t in fresh])}
    for r in no_cve_new:
        t = r.values['_threat']
        if isinstance(t, Threat):
            r.values['_threat'] = keyed[t.canonical_key]


def _wanted_threats(threats, r, adv=None):
    if r.cves:
        return [threats[c].pk for c in r.cves]
    if adv is not None and adv.threat_id:
        return [adv.threat_id]
    return [r.values['_threat']]


def _write_new_advisories(source, new_objs, new_recs, result, revised_threats):
    from ..models import Advisory, AdvisoryAffected
    through = Advisory.threats.through
    Advisory.objects.bulk_create(new_objs, batch_size=500)
    ids = dict(Advisory.objects.filter(intel_source=source, source_advisory_id__in=[o.source_advisory_id
                                                                                    for o in new_objs])
               .values_list('source_advisory_id', 'pk'))
    rows, links = [], []
    for r, want in new_recs:
        pk = ids[r.sid]
        rows += _affected_rows(pk, r.affected)
        links += [through(advisory_id=pk, threat_id=t) for t in want]
    AdvisoryAffected.objects.bulk_create(rows, batch_size=1000)
    through.objects.bulk_create(links, ignore_conflicts=True, batch_size=1000)
    result.new += len(new_objs)
    # A new source record is a material change of its threats, except a score-only signal (EPSS).
    revised_threats.update(t for r, want in new_recs for t in want
                           if r.kind == 'advisory' or r.material['exploited']
                           or r.material['status'] != 'published')


def _rebuild_affected(replace_affected):
    from ..models import AdvisoryAffected
    # The rows are rebuilt from the source; the before / after is in the revision.
    # A catalog product already set (119.3) is carried over to the rebuilt row describing the same product.
    kept = {(a, v.lower(), p.lower(), c, u): prod for a, v, p, c, u, prod in
            AdvisoryAffected.objects.filter(advisory_id__in=list(replace_affected), product__isnull=False)
            .values_list('advisory_id', 'vendor_text', 'product_text', 'cpe', 'purl', 'product_id')}
    AdvisoryAffected.objects.filter(advisory_id__in=list(replace_affected)).delete()
    rows = []
    for pk, aff in replace_affected.items():
        rows += _affected_rows(pk, aff)
    for row in rows:
        row.product_id = kept.get((row.advisory_id, row.vendor_text.lower(), row.product_text.lower(), row.cpe,
                                   row.purl))
    AdvisoryAffected.objects.bulk_create(rows, batch_size=1000)


def _process_batch(source, recs, now, fetch_run, result):
    from ..models import Advisory, AdvisoryRevision, Threat
    through = Advisory.threats.through
    existing = {a.source_advisory_id: a for a in
                Advisory.objects.filter(intel_source=source, source_advisory_id__in=list(recs))
                .select_related('threat').prefetch_related('threats')}

    # Threats of the batch's CVEs (one query).
    all_cves = {c for r in recs.values() for c in r.cves}
    threats = {t.canonical_key: t for t in Threat.objects.filter(canonical_key__in=all_cves)}

    _skip_undescribed_signals(recs, existing, threats, result)

    touched, revised_threats, changed_links = set(), set(), set()

    _assign_cves(recs, existing, threats, now, result, touched, revised_threats)

    _create_missing_cve_threats(recs, threats, all_cves)

    _resolve_no_cve_threats(recs, existing)

    # Write.
    new_objs, new_recs = [], []
    seen_only, upd_objs, threat_moved = [], [], False
    revs, replace_affected, link_add, link_remove = [], {}, [], []
    for sid, r in recs.items():
        vals = {k: v for k, v in r.values.items() if not k.startswith('_')}
        adv = existing.get(sid)
        want = _wanted_threats(threats, r, adv)
        if adv is None:
            obj = Advisory(intel_source=source, source_advisory_id=sid, source='feed', threat_id=want[0],
                           material_state=r.material, content_hash=r.hash, last_seen_at=now, **vals)
            new_objs.append(obj)
            new_recs.append((r, want))
            touched.update(want)
            continue
        have_links = {t.pk for t in adv.threats.all()}
        if set(want) != have_links or adv.threat_id != want[0]:
            link_add += [(adv.pk, t) for t in set(want) - have_links]
            link_remove += [(adv.pk, t) for t in have_links - set(want)]
            changed_links.update(have_links ^ set(want))
            touched.update(have_links | set(want) | ({adv.threat_id} if adv.threat_id else set()))
        moved = adv.threat_id != want[0]
        if moved:
            adv.threat_id = want[0]
            threat_moved = True
        if adv.content_hash == r.hash and not moved:
            seen_only.append(adv.pk)
            result.unchanged += 1
            continue
        changes = revisions.diff(adv.material_state, r.material)
        for k, v in vals.items():
            setattr(adv, k, v)
        if changes and adv.status == 'published':
            adv.status = 'revised'
        if (adv.material_state or {}).get('affected') != r.material['affected'] or not adv.material_state:
            replace_affected[adv.pk] = r.affected
        adv.material_state = r.material
        adv.content_hash = r.hash
        adv.last_seen_at = now
        adv.updated_at = now
        upd_objs.append(adv)
        result.updated += 1
        touched.update(want)
        if changes:
            result.revised += 1
            revs.append(AdvisoryRevision(advisory_id=adv.pk, revision=adv.revision, changes=changes,
                                         is_material=True, at=now, fetch_run=fetch_run))
            revised_threats.update(want)
            revised_threats.update(have_links)

    if new_objs:
        _write_new_advisories(source, new_objs, new_recs, result, revised_threats)
    if upd_objs:
        fields = [f for f in ADVISORY_FIELDS] + ['material_state', 'content_hash', 'last_seen_at', 'updated_at']
        if threat_moved:
            fields.append('threat')
        Advisory.objects.bulk_update(upd_objs, fields, batch_size=500)
    if seen_only:
        Advisory.objects.filter(pk__in=seen_only).update(last_seen_at=now)
    if replace_affected:
        _rebuild_affected(replace_affected)
    if link_add:
        through.objects.bulk_create([through(advisory_id=a, threat_id=t) for a, t in link_add],
                                    ignore_conflicts=True, batch_size=1000)
    for a, t in link_remove:  # rare: a source corrected the CVE list
        through.objects.filter(advisory_id=a, threat_id=t).delete()
    if revs:
        AdvisoryRevision.objects.bulk_create(revs, batch_size=500)

    revised_threats |= changed_links
    return recompute_threats(touched | revised_threats, now, revised_threats)


def _redact(exc):
    text = f'{type(exc).__name__}: {exc}'
    text = re.sub(r'(?i)(token|key|secret|password|authorization)\S*\s*[=:]\s*\S+', r'\1=<redacted>', text)
    return text[:300]


def ingest(source, records: Iterable, *, fetch_run=None, now=None, batch_size=500) -> IngestResult:
    """Write the source's records into the advisory store. See the module
    docstring. Never call inside a request: feeds run in the scheduler."""
    now = now or timezone.now()
    result = IngestResult()
    batch = {}
    consumed = 0  # records read since the last commit (valid, failed or skipped)

    def flush():
        nonlocal consumed
        if batch:
            tx = IngestResult()
            try:
                with transaction.atomic():
                    changed = _process_batch(source, dict(batch), now, fetch_run, tx)
            except Exception as exc:  # noqa: BLE001 - the batch is rolled back; earlier batches stay committed
                result.ok = False
                result.error = _redact(exc)
                return False
            # The batch's counts are taken only once it committed.
            for k in ('new', 'updated', 'revised', 'unchanged', 'skipped'):
                setattr(result, k, getattr(result, k) + getattr(tx, k))
            result.merged_threats += tx.merged_threats
            result.batches += 1
            result.changed_threat_ids |= changed
            batch.clear()
            _notify(source, changed)
        result.committed += consumed
        consumed = 0
        return True

    for record in records:
        result.records_in += 1
        consumed += 1
        if getattr(record, 'kind', None) not in ('advisory', 'threat_signal'):
            result.skipped += 1
            continue
        try:
            rec = normalize(record)
        except (RecordError, ValueError, TypeError) as exc:
            result.failed += 1
            if len(result.errors) < MAX_ERRORS:
                result.errors.append(f'{str(getattr(record, "source_record_id", ""))[:80]}: {str(exc)[:200]}')
            continue
        batch.pop(rec.sid, None)  # dedup inside a batch: the last delivery wins
        batch[rec.sid] = rec
        if len(batch) >= batch_size and not flush():
            return result
    flush()
    return result
