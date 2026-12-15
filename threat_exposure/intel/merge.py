"""Multi-source merge of advisories into threats (119.9, spec sections 8 and 9).

Every source keeps its own Advisory row (its values, its source, its
revision). A Threat holds the **effective** values computed from all of them,
and `Threat.provenance` records which source supplied each effective field
plus the other sources' values shown alongside. Nothing a source said is
overwritten by another source.

Precedence (PROGRAM 1.3, owner brief for 119.9):

* affected products, fixed versions and patch availability: a vendor advisory
  beats an aggregator (ecosystem / CERT), which beats a vulnerability catalog,
  then local (manual, import) rows; only a source that states versions counts;
* severity and CVSS: NVD's CVSS is the default, then the other vulnerability
  catalogs, the vendor, aggregators and local rows; the vendor's (and every
  other source's) value is kept in `provenance["alternatives"]`;
* title and summary: the CVE catalogs, then vendor, aggregator and local rows;
* known exploited (KEV) is a flag: any source can raise it, and only the
  source that raised it can lower it (the flag is "any source currently says
  listed", so a source saying "not listed" never clears another source's
  listing); exploitation status is the strongest any source states;
* EPSS: the scoring source with the latest date;
* rejected: a source marked the CVE rejected, or a vulnerability catalog
  withdrew the CVE record; withdrawn: every source record of the threat is
  withdrawn or rejected. Rejected and withdrawn records are kept (never
  deleted) and stop contributing to the other effective fields; the threat's
  matches show "withdrawn" with every manual status and note kept.

Ties go to the source's `IntelSource.priority` (lower wins), then the oldest
row. Within one source the order never depends on arrival order.

    recompute_threats(threat_ids, now, revised_threat_ids=()) -> set(materially changed ids)
    effective(threat, advisories) -> (fields, provenance)
    merge_threat(src, dst, now) -> dst            (a no-CVE threat into a CVE threat)
    apply_withdrawal(threat_ids_now_gone, threat_ids_reinstated)
"""
from __future__ import annotations

from collections import defaultdict
from datetime import date, datetime
from datetime import timezone as dt_timezone
from decimal import Decimal

from django.db.models import F, Q

from ..scoring import constants as C
from ..vocab import INTEL_WITHDRAWN
from .revisions import EXPLOITED_STATUSES, severity_band

EXPLOITATION_RANK = {'unknown': 0, 'none': 1, 'poc': 2, 'active': 3, 'widespread': 4}
# The effective threat fields whose change is material (re-correlation, triage reopen, alerts).
MATERIAL_THREAT_FIELDS = ('severity', 'kev_listed', 'exploitation_status', 'patch_available', 'rejected',
                          'withdrawn')
THREAT_FIELDS = ('title', 'summary', 'severity', 'cvss_score', 'cvss_version', 'cvss_vector', 'epss_probability',
                 'epss_percentile', 'epss_date', 'kev_listed', 'kev_date_added', 'kev_due_date', 'kev_ransomware',
                 'exploitation_status', 'exploitation_at', 'patch_available', 'rejected', 'withdrawn', 'aliases',
                 'ssvc_automatable', 'ssvc_technical_impact', 'cwe_ids', 'provenance')
GONE = ('rejected', 'withdrawn')


def source_class(adv):
    """'nvd', 'catalog', 'vendor', 'aggregator', 'exploitation', 'scoring',
    'other' or 'local' (no intel source)."""
    src = adv.intel_source if adv.intel_source_id else None
    if src is None:
        return 'local'
    if src.key == 'nvd' or src.key.startswith('nvd-') or src.key.startswith('nvd_'):
        return 'nvd'
    return {'vuln_catalog': 'catalog', 'vendor': 'vendor', 'ecosystem': 'aggregator', 'cert': 'aggregator',
            'exploitation': 'exploitation', 'scoring': 'scoring'}.get(src.kind, 'other')


def source_label(adv):
    return adv.intel_source.key if adv.intel_source_id else f'local:{adv.source}'


ORDER = {
    'affected': ('vendor', 'aggregator', 'catalog', 'nvd', 'local', 'other', 'exploitation', 'scoring'),
    'cvss': ('nvd', 'catalog', 'vendor', 'aggregator', 'local', 'other', 'exploitation', 'scoring'),
    'text': ('nvd', 'catalog', 'vendor', 'aggregator', 'local', 'exploitation', 'other', 'scoring'),
    'kev': ('exploitation', 'nvd', 'catalog', 'vendor', 'aggregator', 'other', 'local', 'scoring'),
    'epss': ('scoring', 'nvd', 'catalog', 'other', 'vendor', 'aggregator', 'exploitation', 'local'),
}


def _ranked(advisories, order):
    rank = {c: i for i, c in enumerate(ORDER[order])}

    def key(a):
        prio = a.intel_source.priority if a.intel_source_id else 1000
        return (rank.get(source_class(a), 99), prio, a.pk or 0)
    return sorted(advisories, key=key)


def _jsonable(v):
    if isinstance(v, Decimal):
        return str(v)
    if isinstance(v, (date, datetime)):
        return v.isoformat()
    return v


def _origin(adv, value):
    return {'source': source_label(adv), 'advisory': adv.pk, 'value': _jsonable(value)}


def _parse_date(v):
    if not v:
        return None
    if isinstance(v, date) and not isinstance(v, datetime):
        return v
    if isinstance(v, datetime):
        return v.date()
    try:
        return date.fromisoformat(str(v)[:10])
    except ValueError:
        return None


def _parse_dt(v):
    from django.utils import timezone
    from django.utils.dateparse import parse_datetime
    if not v:
        return None
    if isinstance(v, datetime):
        dt = v
    else:
        dt = parse_datetime(str(v))
        if dt is None:
            d = _parse_date(v)
            dt = datetime(d.year, d.month, d.day) if d else None
    if dt is not None and timezone.is_naive(dt):
        dt = timezone.make_aware(dt, dt_timezone.utc)  # 119.6: django.utils.timezone.utc is gone in Django 5
    return dt


def _states_versions(adv):
    """True when the advisory states affected or fixed versions."""
    if adv.fixed_version or adv.affected_versions:
        return True
    ms = adv.material_state or {}
    return bool(ms.get('fixed_versions') or any(a.get('ranges') or a.get('fixed') for a in ms.get('affected', ())))


def effective(threat, advisories):
    """(fields, provenance) of the threat from its source advisories."""
    advisories = list(advisories)
    live = [a for a in advisories if a.is_active and a.status not in GONE]
    fields, prov, alts = {}, {}, {}
    prov['sources'] = sorted({source_label(a) for a in advisories})

    # Rejected / withdrawn (computed over every row, live or not).
    rejecting = [a for a in advisories if a.is_active and (
        a.status == 'rejected' or (a.status == 'withdrawn' and source_class(a) in ('nvd', 'catalog')))]
    fields['rejected'] = bool(rejecting)
    if rejecting:
        prov['rejected'] = _origin(rejecting[0], rejecting[0].status)
    feed_rows = [a for a in advisories if a.is_active]
    fields['withdrawn'] = bool(feed_rows) and all(a.status in GONE for a in feed_rows) and not fields['rejected']
    if fields['withdrawn']:
        prov['withdrawn'] = _origin(feed_rows[0], 'withdrawn')
    if not live:
        # Nothing left to merge: keep the last effective values, only the flags move.
        return fields, prov

    for a in _ranked(live, 'text'):
        if a.title and a.title != a.key:
            fields['title'] = a.title[:300]
            prov['title'] = _origin(a, '')
            break
    for a in _ranked(live, 'text'):
        if a.description:
            fields['summary'] = a.description[:4000]
            prov['summary'] = _origin(a, '')
            break

    # Severity and CVSS: NVD first; every other source's value is shown alongside.
    cvss_rows = [a for a in _ranked(live, 'cvss') if a.cvss_score is not None or a.severity]
    if cvss_rows:
        best = next((a for a in cvss_rows if a.cvss_score is not None), cvss_rows[0])
        fields['cvss_score'] = best.cvss_score
        fields['cvss_version'] = best.cvss_version if best.cvss_score is not None else ''
        fields['cvss_vector'] = best.cvss_vector if best.cvss_score is not None else ''
        fields['severity'] = severity_band(best.severity, best.cvss_score) if best.cvss_score is not None \
            else severity_band(best.severity)
        prov['severity'] = _origin(best, fields['severity'])
        prov['cvss'] = _origin(best, best.cvss_score)
        alts['severity'] = [dict(_origin(a, severity_band(a.severity, a.cvss_score)), cvss=_jsonable(a.cvss_score),
                                 cvss_version=a.cvss_version) for a in cvss_rows if a is not best]

    # Affected / fixed versions and patch availability: vendor first.
    stating = [a for a in _ranked(live, 'affected') if _states_versions(a)]
    if stating:
        prov['affected'] = _origin(stating[0], (stating[0].material_state or {}).get('fixed_versions')
                                   or ([stating[0].fixed_version] if stating[0].fixed_version else []))
        alts['affected'] = [_origin(a, (a.material_state or {}).get('fixed_versions') or []) for a in stating[1:]]
    patch = None
    for a in _ranked(live, 'affected'):
        sig = (a.signals or {}).get('patch_available')
        if sig is not None:
            patch = bool(sig)
        elif _states_versions(a) and ((a.material_state or {}).get('fixed_versions') or a.fixed_version):
            patch = True
        elif a.patch_available_on:
            patch = True
        if patch is not None:
            prov['patch_available'] = _origin(a, patch)
            break
    fields['patch_available'] = patch

    # Known exploited: any source can raise it; only that source can lower it (its row changes).
    listing = [a for a in _ranked(live, 'kev') if (a.signals or {}).get('kev_listed')]
    fields['kev_listed'] = bool(listing)
    if listing:
        k = listing[0]
        sig = k.signals
        fields['kev_date_added'] = _parse_date(sig.get('kev_date_added'))
        fields['kev_due_date'] = _parse_date(sig.get('kev_due_date'))
        rw = sig.get('kev_ransomware') or ''
        fields['kev_ransomware'] = rw if rw in ('known', 'unknown') else ''
        prov['kev'] = _origin(k, True)
        alts['kev'] = [_origin(a, True) for a in listing[1:]]
    else:
        fields.update(kev_date_added=None, kev_due_date=None, kev_ransomware='')

    best_status, best_adv, first_at = 'unknown', None, None
    for a in live:
        st = (a.signals or {}).get('exploitation_status') or ''
        if st not in EXPLOITATION_RANK:
            st = 'unknown'
        if a.exploited or (a.signals or {}).get('kev_listed'):
            st = max(st, 'active', key=EXPLOITATION_RANK.get)
        if EXPLOITATION_RANK[st] > EXPLOITATION_RANK[best_status] or (
                best_adv is not None and st == best_status and a.pk < best_adv.pk):
            best_status, best_adv = st, a
        at = _parse_dt((a.signals or {}).get('exploitation_at'))
        if at and st in EXPLOITED_STATUSES and (first_at is None or at < first_at):
            first_at = at
    fields['exploitation_status'] = best_status
    fields['exploitation_at'] = first_at
    if best_adv is not None and best_status != 'unknown':
        prov['exploitation'] = _origin(best_adv, best_status)

    epss = [a for a in _ranked(live, 'epss') if (a.signals or {}).get('epss_probability') is not None]
    if epss:
        pick = max(epss, key=lambda a: (str(a.signals.get('epss_date') or ''), -epss.index(a)))
        fields['epss_probability'] = pick.signals.get('epss_probability')
        fields['epss_percentile'] = pick.signals.get('epss_percentile')
        fields['epss_date'] = _parse_date(pick.signals.get('epss_date'))
        prov['epss'] = _origin(pick, pick.signals.get('epss_probability'))

    # 119.6: SSVC decision points from the highest-ranked source stating them (CISA ADP is an exploitation
    # / catalog source); CWE ids are the union over the live sources (vendor first, at most 20).
    for key in ('ssvc_automatable', 'ssvc_technical_impact'):
        stating = [a for a in _ranked(live, 'kev') if (a.signals or {}).get(key)]
        fields[key] = stating[0].signals[key] if stating else ''
        if stating:
            prov[key] = _origin(stating[0], fields[key])
    cwes = []
    for a in _ranked(live, 'affected'):
        for c in (a.signals or {}).get('cwe_ids') or ():
            if c not in cwes:
                cwes.append(c)
    fields['cwe_ids'] = cwes[:20]

    aliases = set()
    for a in live:
        aliases.update(a.aliases or ())
        if a.source_advisory_id and a.source_advisory_id != threat.canonical_key:
            aliases.add(a.source_advisory_id)
    aliases.discard(threat.canonical_key)
    fields['aliases'] = sorted(aliases)[:200]
    prov['alternatives'] = {k: v for k, v in alts.items() if v}
    return fields, prov


def _material_snapshot(threat):
    return tuple(getattr(threat, f) for f in MATERIAL_THREAT_FIELDS)


def advisories_by_threat(threat_ids):
    """{threat_id: [Advisory]} over the FK and the multi-CVE links (bounded:
    one query plus one prefetch)."""
    from ..models import Advisory
    out = defaultdict(list)
    if not threat_ids:
        return out
    ids = set(threat_ids)
    rows = (Advisory.objects.filter(Q(threat_id__in=ids) | Q(threats__in=ids)).distinct()
            .select_related('intel_source').prefetch_related('threats').order_by('pk'))
    for a in rows:
        linked = {t.pk for t in a.threats.all()}
        if a.threat_id:
            linked.add(a.threat_id)
        for tid in linked & ids:
            out[tid].append(a)
    return out


def recompute_threats(threat_ids, now, revised_threat_ids=()):
    """Recompute the effective fields of the threats. Returns the ids whose
    effective data changed materially (or that had a material advisory
    revision), with `last_material_change_at` set to `now`."""
    from ..models import Threat
    threat_ids = {t for t in threat_ids if t}
    if not threat_ids:
        return set()
    revised = set(revised_threat_ids)
    by_threat = advisories_by_threat(threat_ids)
    threats = list(Threat.objects.filter(pk__in=threat_ids))
    changed, gone, back, dirty = set(), set(), set(), []
    for t in threats:
        before = _material_snapshot(t)
        was_gone = t.rejected or t.withdrawn
        fields, prov = effective(t, by_threat.get(t.pk, ()))
        for k, v in fields.items():
            setattr(t, k, v)
        t.provenance = prov
        if _material_snapshot(t) != before or t.pk in revised:
            t.last_material_change_at = now
            changed.add(t.pk)
        is_gone = t.rejected or t.withdrawn
        if is_gone and not was_gone:
            gone.add(t.pk)
        elif was_gone and not is_gone:
            back.add(t.pk)
        t.updated_at = now
        dirty.append(t)
    if dirty:
        Threat.objects.bulk_update(dirty, list(THREAT_FIELDS) + ['last_material_change_at', 'updated_at'],
                                   batch_size=500)
    apply_withdrawal(gone, back)
    return changed


def apply_withdrawal(gone_ids, reinstated_ids):
    """Matches of a rejected / withdrawn threat show "withdrawn"; manual
    status, note, author and finding stay. A reinstated threat's matches go
    back to the recorded status, else "requires verification" until the next
    correlation recomputes them. Nothing is deleted."""
    from ..models import AdvisoryMatch
    if gone_ids:
        AdvisoryMatch.objects.filter(threat_id__in=gone_ids).exclude(status=INTEL_WITHDRAWN).update(
            status=INTEL_WITHDRAWN, computed_status=INTEL_WITHDRAWN)
    if reinstated_ids:
        qs = AdvisoryMatch.objects.filter(threat_id__in=reinstated_ids, status=INTEL_WITHDRAWN)
        qs.exclude(manual_status='').update(status=F('manual_status'),
                                            computed_status=C.INTEL_REQUIRES_VERIFICATION)
        qs.filter(manual_status='').update(status=C.INTEL_REQUIRES_VERIFICATION,
                                           computed_status=C.INTEL_REQUIRES_VERIFICATION)


MANUAL_FIELDS = ('manual_status', 'manual_note', 'manual_version', 'manual_by', 'manual_at')


def merge_threat(src, dst, now):
    """Merge the no-CVE threat `src` into the CVE threat `dst` (a CVE was
    assigned later). Its advisories, links, triage, news, alerts, watchlist
    entries and campaigns move to `dst`. A match moves unless `dst` already has
    one for the same customer and inventory item: then the recorded status,
    note and finding are copied to that match when it has none, and the `src`
    match stays on `src`, no longer current. `src` is kept with `merged_into`
    set. Nothing is deleted."""
    from ..models import (Advisory, AdvisoryMatch, IntelAlertEvent, NewsItem, RemediationCampaign, ThreatTriage,
                          WatchlistEntry)
    if src.pk == dst.pk:
        return dst
    Advisory.objects.filter(threat=src).update(threat=dst)
    through = Advisory.threats.through
    adv_ids = list(through.objects.filter(threat_id=src.pk).values_list('advisory_id', flat=True))
    if adv_ids:
        through.objects.bulk_create([through(advisory_id=a, threat_id=dst.pk) for a in adv_ids],
                                    ignore_conflicts=True)
        through.objects.filter(threat_id=src.pk).delete()  # link rows only; the advisories stay
    twins = {(m.organization_id, m.match_key): m for m in AdvisoryMatch.objects.filter(threat=dst)}
    for m in AdvisoryMatch.objects.filter(threat=src):
        twin = twins.get((m.organization_id, m.match_key))
        if twin is None:
            AdvisoryMatch.objects.filter(pk=m.pk).update(threat=dst)
            continue
        update = {}
        if m.manual_status and not twin.manual_status:
            update.update({f: getattr(m, f) for f in MANUAL_FIELDS})
            update['status'] = m.manual_status if twin.status != INTEL_WITHDRAWN else twin.status
        if m.finding_id and not twin.finding_id:
            update['finding_id'] = m.finding_id
        if update:
            AdvisoryMatch.objects.filter(pk=twin.pk).update(**update)
        AdvisoryMatch.objects.filter(pk=m.pk).update(is_current=False, last_correlated_at=now)
    for model in (ThreatTriage, NewsItem, IntelAlertEvent, WatchlistEntry, RemediationCampaign):
        model.objects.filter(threat=src).update(threat=dst)
    src.merged_into = dst
    src.last_material_change_at = now
    src.save(update_fields=['merged_into', 'last_material_change_at', 'updated_at'])
    return dst
