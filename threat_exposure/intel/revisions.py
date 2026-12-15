"""Material-change detection and revision history (119.9, spec section 9).

An advisory is re-delivered by its feed again and again. Each delivery is
reduced to:

* a **material state**: the fields that can change whether, or how badly, a
  customer is affected: the affected products and version ranges, the fixed
  versions, the severity band, the exploited flag, the rejected / withdrawn
  status and the CVE ids (which decide the threat grouping);
* a **content hash** over the whole normalized record, with text whitespace
  collapsed and references sorted, so a reordered reference list is no change.

The store (intel.store) compares both with what it holds:

* same hash               -> only `last_seen_at` moves;
* same material state     -> the stored values are refreshed quietly (a
                             corrected description typo), no revision;
* material state differs  -> the values are written, an AdvisoryRevision
                             records {field: [before, after]} for the material
                             fields only, and the advisory's threats are
                             reported as materially changed.

Pure functions; nothing here touches the database.
"""
from __future__ import annotations

import hashlib
import json
from decimal import Decimal

MATERIAL_FIELDS = ('affected', 'fixed_versions', 'severity_band', 'exploited', 'status', 'cve_ids')
SEVERITY_BANDS = ('critical', 'high', 'medium', 'low')
EXPLOITED_STATUSES = ('active', 'widespread')


def severity_band(severity, cvss_score=None):
    """The severity band: the stated severity, else the CVSS qualitative band
    (9.0 critical, 7.0 high, 4.0 medium, above 0 low), else '' (unknown)."""
    sev = (severity or '').strip().lower()
    if sev in SEVERITY_BANDS:
        return sev
    if cvss_score in (None, ''):
        return ''
    try:
        score = float(cvss_score)
    except (TypeError, ValueError):
        return ''
    if score >= 9.0:
        return 'critical'
    if score >= 7.0:
        return 'high'
    if score >= 4.0:
        return 'medium'
    return 'low' if score > 0 else ''


def _ranges(ranges):
    out = []
    for r in ranges or ():
        if isinstance(r, dict):
            out.append({k: str(r.get(k) or '').strip() for k in ('scheme', 'introduced', 'fixed', 'last_affected',
                                                                  'limit') if str(r.get(k) or '').strip()})
    return sorted(out, key=lambda d: json.dumps(d, sort_keys=True))


def _strs(values):
    return sorted({str(v).strip() for v in values or () if str(v).strip()})


def canonical_affected(affected):
    """Order-independent form of the affected product list."""
    rows = []
    for a in affected or ():
        row = {
            'vendor': (a.get('vendor') or '').strip().lower(),
            'product': (a.get('product') or '').strip().lower(),
            'cpe': (a.get('cpe') or '').strip().lower(),
            'purl': (a.get('purl') or '').strip().lower(),
            'ranges': _ranges(a.get('version_ranges')),
            'fixed': _strs(a.get('fixed_versions')),
            'components': _strs(a.get('components')),
            'configurations': _strs(a.get('configurations')),
            'platform': (a.get('platform') or '').strip().lower(),
        }
        if a.get('security_updates'):  # 119.9: only when given, so older canonical forms are unchanged
            row['updates'] = _strs(a.get('security_updates'))
        rows.append(row)
    return sorted(rows, key=lambda d: json.dumps(d, sort_keys=True))


def is_exploited(values, signals):
    return bool(values.get('exploited') or (signals or {}).get('kev_listed')
                or (signals or {}).get('exploitation_status') in EXPLOITED_STATUSES)


def material_state(values, affected, signals):
    """The material fields of one normalized record (JSON-safe)."""
    fixed = set(_strs([values.get('fixed_version')]))
    for a in affected or ():
        fixed.update(_strs(a.get('fixed_versions')))
    status = values.get('status') or 'published'
    return {
        'affected': canonical_affected(affected),
        'fixed_versions': sorted(fixed),
        'severity_band': severity_band(values.get('severity'), values.get('cvss_score')),
        'exploited': is_exploited(values, signals),
        # "revised" vs "published" is the source's bookkeeping, not a change of substance.
        'status': status if status in ('rejected', 'withdrawn') else 'published',
        'cve_ids': sorted(values.get('cve_ids') or ()),
    }


def diff(before, after):
    """{field: [before, after]} of the material fields that differ. An empty
    `before` (an advisory stored before 119.9) is a baseline, not a change."""
    if not before:
        return {}
    return {f: [before.get(f), after.get(f)] for f in MATERIAL_FIELDS if before.get(f) != after.get(f)}


def _jsonable(v):
    if isinstance(v, Decimal):
        return str(v.normalize())
    if hasattr(v, 'isoformat'):
        return v.isoformat()
    if isinstance(v, str):
        return ' '.join(v.split())
    if isinstance(v, (list, tuple)):
        return [_jsonable(x) for x in v]
    if isinstance(v, dict):
        return {k: _jsonable(x) for k, x in v.items()}
    return v


def content_hash(values, affected, signals):
    """sha256 of the normalized record; references are compared as a set and
    text whitespace is collapsed, so reordering or re-wrapping is no change."""
    doc = dict(values)
    doc['references'] = _strs(doc.get('references'))
    doc['aliases'] = _strs(doc.get('aliases'))
    doc.pop('modified_at', None)  # a new timestamp alone is not new content
    if not doc.get('mitigations'):
        doc.pop('mitigations', None)  # 119.9: records without mitigations hash as before
    body = {'v': _jsonable(doc), 'a': canonical_affected(affected), 's': _jsonable(signals or {})}
    return hashlib.sha256(json.dumps(body, sort_keys=True, default=str).encode()).hexdigest()
