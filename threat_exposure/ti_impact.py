"""119.10 Customer impact correlation with explanations (spec sections 10 and 11).

The primary feature of Phase 119: for every threat, which customers use (or
could use) the affected product, on which assets and services, at which
version, how exposed, with which documented safeguards, who is responsible,
what is missing and what a technician should verify. Everything is read from
authorized, stored records; nothing is probed or scanned (spec 10.17 / 10.18).

Public API (used by the 119.13-119.19 pages and workflows; also re-exported
through ``threat_exposure.intel`` as ``correlate_org``):

    correlate_customer(org, *, threat_ids=None, now=None) -> dict
        Re-derive the customer's AdvisoryMatch rows (all threats, or only
        ``threat_ids``). Returns {'created', 'updated', 'retired', 'changed',
        'matches'}; ``changed`` is True when anything the score reads changed
        (the caller queues the recalculation, never inline in a page).
    candidate_customer_ids(threat_ids) -> set[int]
        Customers that may be affected by these threats: an indexed lookup of
        current inventory observations on the threats' catalog products (and
        their families), customers with matches for them, customers whose
        documentation has not been inventoried yet (name matching) and, for
        non-CVE threats, customers in a targeted industry or region.
    status_rank(status) -> int, strongest(statuses) -> status
        Ordering of the match statuses (0 = most severe).
    explanation_text(match) -> str
        The stored explanation as plain text (reports, tickets, AI context).

Inventory read per customer
    The current 119.5 technology inventory (``InventoryObservation``: catalog
    product ids, versions, freshness, conflicts, source records) once the
    ``ti_inventory`` task has written it for the customer; until then the
    118.25 reads of documented services, assets and RMM software (AUDIT D3),
    resolved through the same catalog in memory. Documentation ages: it is
    fresh for the module's default freshness days after its last edit (G2).

Matching (spec 10.19-10.21)
    * ``exact``     the inventory and the advisory name the same catalog product
                    (``hardware`` / ``firmware`` when the product or fact is one);
    * ``family``    the advisory names the product family of the inventory
                    product (e.g. "Windows Server" for Windows Server 2022);
                    when only the inventory names the family the customer
                    *could* use the affected product: potentially affected;
    * ``fuzzy``     name containment for a product the catalog cannot identify:
                    potentially affected at most, never confirmed (audit B7);
    * ``scanner``   an open finding of a vulnerability scanner import (119.23)
                    naming the CVE: evidence added to the inventory match of
                    the same asset, else a match of its own for that host:
                    potentially affected on a finding seen within
                    SCANNER_FRESH_DAYS, requires verification when older (a
                    scanner result is strong evidence but never confirms by
                    itself: plugins have false positives); findings no longer
                    reported are not evidence;
    * ``industry`` / ``region``  non-CVE threats targeting the customer's
                    industry or region: requires verification, never implies a
                    compromise (spec 11.25).
    Versions are compared with the product's own scheme (119.3 comparator),
    fixed-build lists for vendors that backport fixes, components and
    configuration prerequisites (documented nowhere = verify, potentially
    affected at most), installed security updates with supersedence.

Statuses (scoring.constants INTEL_*; spec 10.23-10.31)
    confirmed affected     deterministic product match, the vendor confirmed on
                           both sides, the version inside the range, the
                           evidence fresh and not conflicting, no unverifiable
                           component / configuration / update condition;
    potentially affected   inside the range otherwise;
    version unknown        no version recorded; patch status unknown: the
                           advisory gives no range or fixed version;
    requires verification  stale evidence outside the range, a version that
                           cannot be ordered, a backported-fix product without
                           a fixed build, any non-CVE threat;
    not affected           outside the range on fresh evidence;
    remediated             an applicable update (or one superseding it) is
                           installed according to fresh evidence;
    mitigated / remediated / not affected / requires verification / confirmed
    affected recorded by a technician are kept until the detected version
    changes. A safeguard (WAF, geo restriction, endpoint protection) is listed
    as context only and never sets mitigated or remediated (spec 10.33).
    ``evidence_state`` tells insufficient, conflicting and stale evidence apart.

Every match stores ``explanation``: lines of {"kind", "text", "url"} where
kind is evidence, context, safeguard, missing, verify, responsible or source,
with links to the evidence records and the source advisory (spec 10.34-10.45).

Performance (spec 24): a fixed number of queries per customer whatever the
number of assets, observations or advisories (indexed product ids, chunked
``IN`` lookups, bulk writes); matches keyed by threat so two feeds describing
one CVE produce one match.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import timedelta

from django.db import transaction
from django.db.models import Exists, OuterRef, Q
from django.urls import NoReverseMatch, reverse
from django.utils import timezone

from .catalog import lifecycle as LC
from .catalog import normalize as N
from .catalog import versions as V
from .inventory import fingerprints as FPS
from .scoring import constants as C
from .vocab import INTEL_WITHDRAWN

CHUNK = 500
NONCVE_WINDOW_DAYS = 180
SCANNER_FRESH_DAYS = 30
MAX_SCANNER_FINDINGS = 20000
MAX_EXPLANATION_LINES = 40
STATUS_ORDER = (C.INTEL_CONFIRMED_AFFECTED, C.INTEL_POTENTIALLY_AFFECTED, C.INTEL_REQUIRES_VERIFICATION,
                C.INTEL_VERSION_UNKNOWN, C.INTEL_PATCH_STATUS_UNKNOWN, C.INTEL_MITIGATED, C.INTEL_REMEDIATED,
                C.INTEL_NOT_AFFECTED, INTEL_WITHDRAWN)
CONFIRMING_BASES = frozenset({'exact', 'family', 'hardware', 'firmware'})
EFFECTIVE_CONTROL_STATES = frozenset({C.VERIFIED_EFFECTIVE, C.ENABLED_UNVERIFIED, C.PARTIALLY_IMPLEMENTED,
                                      C.COMPENSATING_CONTROL, C.MONITORING_ONLY})
NONCVE_CATEGORY = {
    'phishing': C.EMAIL, 'bec': C.EMAIL, 'identity': C.IDENTITY, 'auth_provider_incident': C.IDENTITY,
    'cloud_incident': C.CLOUD_SAAS, 'outage': C.CLOUD_SAAS, 'supply_chain': C.THIRD_PARTY,
    'vendor_compromise': C.THIRD_PARTY, 'vendor_breach': C.THIRD_PARTY, 'rmm_compromise': C.REMOTE_ACCESS,
    'browser_extension': C.ENDPOINT, 'campaign': C.MONITORING, 'industry': C.MONITORING, 'regional': C.MONITORING,
}
# Customer-wide safeguards read for non-CVE threats (spec 11.23: MFA, conditional access, e-mail security).
NONCVE_SAFEGUARD_CATEGORIES = (C.IDENTITY, C.EMAIL, C.CLOUD_SAAS, C.HUMAN)


def status_rank(status):
    try:
        return STATUS_ORDER.index(status)
    except ValueError:
        return len(STATUS_ORDER)


def strongest(statuses):
    """The most severe status of `statuses` (None for none)."""
    statuses = [s for s in statuses if s]
    return min(statuses, key=status_rank) if statuses else None


def _url(name, *args):
    try:
        return reverse(name, args=args)
    except NoReverseMatch:  # pragma: no cover - an app not installed
        return ''


def _ago(now, when):
    if not when:
        return 'never'
    secs = max(0, (now - when).total_seconds())
    if secs < 5400:
        return f'{max(1, int(secs // 60))} minutes ago'
    if secs < 2 * 86400:
        return f'{int(round(secs / 3600))} hours ago'
    return f'{int(secs // 86400)} days ago'


# --- inventory items ---------------------------------------------------------------------------------------------

@dataclass
class Item:
    key: str                       # AdvisoryMatch.match_key
    kind: str                      # AdvisoryMatch.inventory_kind
    label: str
    vendor: str
    product: str
    version: str
    fact: str = ''                 # os / software / firmware / hardware / service
    product_id: int = None
    manufacturer_id: int = None    # manufacturer the catalog recognized in the reported vendor / text
    manufacturer_name: str = ''
    stale: bool = False
    conflicting: bool = False
    connected: bool = True
    verified: bool = False
    source: str = 'documentation'
    source_label: str = ''
    synced_at: object = None
    scope: str = None
    category: str = C.ENDPOINT
    service_id: int = None
    asset_id: int = None
    software_id: int = None
    identity_id: int = None
    observation_ids: tuple = ()
    url: str = ''
    legacy_keys: tuple = ()        # earlier match keys of the item (SHA-1 -> SHA-256 transition)
    padded: str = field(default='', repr=False)


def _service_scopes(org):
    """(services by id, asset id -> first service) of the customer (two queries)."""
    from .models import ExternalService
    services = {s.pk: s for s in ExternalService.objects.filter(organization=org, is_archived=False)
                .select_related('responsible_technician', 'technical_owner').order_by('pk')}
    through = ExternalService.assets.through
    asset_service = {}
    for sid, aid in (through.objects.filter(externalservice_id__in=list(services))
                     .order_by('externalservice_id').values_list('externalservice_id', 'asset_id')):
        asset_service.setdefault(aid, sid)
    return services, asset_service


def _scope_for_asset(asset_id, asset_service):
    sid = asset_service.get(asset_id)
    if sid is not None:
        return f'service:{sid}', C.EXTERNAL_EXPOSURE, sid
    return f'asset:{asset_id}', C.ENDPOINT, None


def _legacy_items(org, now, services, asset_service, doc_days):
    """The 118.25 reads (documentation and RMM software) for a customer the
    technology inventory has not covered yet, as Items."""
    from .intel import correlation as legacy
    out = []
    doc_cutoff = now - timedelta(days=doc_days)
    for it in legacy.inventory(org, now):
        svc = it.get('service')
        asset = it.get('asset')
        asset_id = asset.pk if asset is not None else it.get('asset_id')
        stale = bool(it.get('stale'))
        if it.get('source') == 'documentation' and it.get('synced_at') and it['synced_at'] < doc_cutoff:
            stale = True   # audit G2: documentation is not fresh forever
        kind = it['kind']
        url = ''
        if kind == 'service':
            url = _url('threat_exposure:exposure_list', org.pk)
        elif asset_id:
            url = _url('assets:asset_detail', asset_id)
        fact = {'service:app': 'service', 'service:os': 'os', 'asset:hw': 'firmware' if it.get('version') else
                'hardware', 'asset:os': 'os'}.get(':'.join(it['key'].split(':')[::2][:2]), 'software')
        out.append(Item(
            key=it['key'][:80], kind=kind, label=it['label'], vendor=it.get('vendor') or '', product=it['product'],
            version=(it.get('version') or '')[:120], fact=fact, stale=stale, connected=it.get('connected', True),
            source=it.get('source', 'documentation'),
            source_label='RMM software inventory' if kind == 'software' else 'Documentation',
            synced_at=it.get('synced_at'), scope=it['scope'], category=it['category'],
            service_id=svc.pk if svc is not None else None, asset_id=asset_id, software_id=it.get('software_id'),
            url=url))
    return out


def _obs_key(o):
    rec = o.source_record_id or ''
    if o.adapter_key == 'external_services' and rec.startswith('external-service:'):
        return f'service:{rec.split(":", 1)[1]}:{"os" if o.kind == "os" else "app"}'
    if o.adapter_key == 'assets' and rec.startswith('asset:'):
        return f'{rec}:{"os" if o.kind == "os" else "hw" if o.kind == "firmware" else "model"}'
    return FPS.match_key(o.adapter_key, rec, o.kind, o.fingerprint or o.pk)


def _obs_legacy_keys(o):
    """Keys an AdvisoryMatch of `o` may still carry from before the SHA-256 change."""
    if _obs_key(o)[:len(FPS.MATCH_PREFIX)] != FPS.MATCH_PREFIX:
        return ()
    return FPS.match_key_candidates(o.adapter_key, o.source_record_id or '', o.kind, o.fingerprint,
                                    getattr(o, 'legacy_fingerprint', None), o.pk)


def _observation_items(org, now, rows, asset_service):
    """Current inventory observations (119.5) as Items; installed updates per asset."""
    out, installed = [], {}
    identity_asset = {}
    for o in rows:
        if o.asset_identity_id and o.asset_identity and o.asset_identity.primary_asset_id:
            identity_asset[o.asset_identity_id] = o.asset_identity.primary_asset_id
    for o in rows:
        asset_id = o.asset_id or identity_asset.get(o.asset_identity_id)
        if o.kind in ('patch_installed', 'patch_missing'):
            subject = ('asset', asset_id) if asset_id else ('identity', o.asset_identity_id)
            installed.setdefault(subject, {'installed': set(), 'missing': set(), 'stale': False})
            bucket = 'installed' if o.kind == 'patch_installed' else 'missing'
            installed[subject][bucket].add(N.normalize_update_id(o.product_reported or o.version_reported))
            installed[subject]['stale'] |= o.is_stale(now)
            continue
        if o.kind == 'protection':
            continue
        if o.external_service_id:
            scope, cat, svc_id = f'service:{o.external_service_id}', C.EXTERNAL_EXPOSURE, o.external_service_id
        elif asset_id:
            scope, cat, svc_id = _scope_for_asset(asset_id, asset_service)
        elif o.rmm_device_id:
            scope, cat, svc_id = f'rmm-device:{o.rmm_device_id}'[:60], C.ENDPOINT, None
        elif o.mdm_device_id:
            scope, cat, svc_id = f'mdm-device:{o.mdm_device_id}'[:60], C.ENDPOINT, None
        else:
            scope, cat, svc_id = None, C.CLOUD_SAAS if o.kind == 'service' else C.ENDPOINT, None
        subject = o.subject_label or (f'asset {asset_id}' if asset_id else o.rmm_device_id or o.mdm_device_id)
        label = f'{subject}: {o.product_reported}'[:300] if subject else o.product_reported[:300]
        url = o.evidence_reference if (o.evidence_reference or '').startswith('/') else ''
        if not url:
            if o.external_service_id:
                url = _url('threat_exposure:exposure_list', org.pk)
            elif asset_id:
                url = _url('assets:asset_detail', asset_id)
            elif o.product_id:
                url = _url('threat_exposure:ti_inventory_product', org.pk, o.product_id)
            else:
                url = _url('threat_exposure:ti_inventory_customer', org.pk)
        out.append(Item(
            key=_obs_key(o), kind='inventory', label=label, vendor=o.vendor_reported or '',
            product=o.product_reported or '', version=(o.normalized_version or o.version_reported or '')[:120],
            fact=o.kind, product_id=o.product_id if o.match_basis in ('exact', '') else None,
            stale=o.is_stale(now), conflicting=o.verification == 'conflicting',
            verified=o.verification == 'technician_verified',
            connected=not (o.source == 'integration' and o.is_stale(now)),
            source='documentation' if o.source in ('manual', 'clientst0r_record') else 'integration',
            source_label=o.source_label or o.get_source_display(), synced_at=o.last_sync_at or o.observed_at,
            scope=scope, category=cat, service_id=svc_id, asset_id=asset_id, identity_id=o.asset_identity_id,
            observation_ids=(o.pk,), url=url, legacy_keys=_obs_legacy_keys(o)))
    return out, installed


def _load_items(org, now, services, asset_service):
    from .models import InventoryObservation, ThreatExposureSettings
    days = int(ThreatExposureSettings.get().default_freshness_days or 180)
    rows = list(InventoryObservation.objects.filter(organization=org, is_current=True)
                .select_related('asset_identity').order_by('pk'))
    if rows:
        items, installed = _observation_items(org, now, rows, asset_service)
        return items, installed, 'inventory'
    return _legacy_items(org, now, services, asset_service, days), {}, 'legacy'


def _resolve_items(items, idx):
    from .catalog import resolver
    matches = resolver.resolve_many([(it.vendor, it.product, it.version) for it in items], index=idx)
    for it, m in zip(items, matches):
        if it.product_id is None and it.kind != 'inventory' and m.deterministic:
            it.product_id = m.product_id
        # Only a manufacturer recognized in the reported vendor or product text counts as the inventory naming its
        # vendor (the catalog product's own manufacturer is inferred, not reported).
        mid, _unknown = idx.manufacturer_for(it.vendor, it.product)
        mfr = idx.manufacturers.get(mid) if mid else None
        it.manufacturer_id = getattr(mfr, 'pk', None)
        it.manufacturer_name = getattr(mfr, 'name', '') or ''
        it.padded = f' {_norm(it.product)} '


def _norm(text):
    from .intel.correlation import norm
    return norm(text)


# --- advisory entries --------------------------------------------------------------------------------------------

@dataclass
class Entry:
    advisory: object
    affected: object               # AdvisoryAffected or None (a local advisory without affected rows)
    product_id: int
    vendor_text: str
    product_text: str
    ranges: object
    fixed: str
    fixed_builds: tuple
    updates: tuple
    components: tuple
    configurations: tuple
    platform: str
    needle: str

    @property
    def vendor_named(self):
        return bool(self.vendor_text.strip() or (self.affected is not None and (self.affected.cpe
                                                                                 or self.affected.purl)))


def _entry_from_affected(a, product):
    from .intel import affected as A
    adv = a.advisory
    ranges = list(a.version_ranges or [])
    fixed_list = [f for f in (a.fixed_versions or []) if str(f or '').strip()]
    backports = bool(product is not None and product.backports_fixes)
    fixed, builds = '', ()
    if ranges:
        builds = tuple(fixed_list) if backports else ()
    elif len(fixed_list) == 1:
        fixed = fixed_list[0]
    elif len(fixed_list) > 1:
        ranges, builds = '*', tuple(fixed_list)
    elif adv.affected_versions:
        ranges = adv.affected_versions
    else:
        fixed = adv.fixed_version or ''
    return Entry(adv, a, a.product_id, a.vendor_text or adv.vendor or '', a.product_text or adv.product or '',
                 ranges, fixed, builds, tuple(A.required_updates(a, adv)), tuple(a.affected_components or ()),
                 tuple(a.configuration_prerequisites or ()), a.platform or '',
                 _norm(a.match_key or a.product_text or adv.product))


def _entry_from_advisory(adv, idx):
    from .intel import affected as A
    m = idx.resolve(adv.vendor or '', adv.product or '', '', suggest=False)
    return Entry(adv, None, m.product_id if m.deterministic else None, adv.vendor or '', adv.product or '',
                 adv.affected_versions or '', adv.fixed_version or '', (), tuple(A.kb_ids(adv.remediation)),
                 (), (), '', _norm(adv.product))


def _ngrams(text, n_max=5):
    toks = _norm(text).split()
    out = set()
    for n in range(1, min(n_max, len(toks)) + 1):
        for i in range(len(toks) - n + 1):
            out.add(' '.join(toks[i:i + n]))
    return out


def _advisory_scope_q(org, prefix='advisory__'):
    return Q(**{f'{prefix}is_active': True}) & (Q(**{f'{prefix}organization__isnull': True})
                                                 | Q(**{f'{prefix}organization': org}))


def _load_products(ids):
    """Catalog products by id with their ancestors and children (bounded number of queries)."""
    from .models import Product
    ids = set(i for i in ids if i)
    products = {}
    todo = set(ids)
    for _depth in range(4):
        if not todo:
            break
        fetched = {p.pk: p for p in Product.objects.filter(pk__in=todo).select_related('manufacturer')}
        products.update(fetched)
        todo = {p.parent_id for p in fetched.values() if p.parent_id and p.parent_id not in products}
    if ids:
        for p in Product.objects.filter(parent_id__in=ids).select_related('manufacturer'):
            products.setdefault(p.pk, p)
    return products


def _ancestors(pid, products):
    out, seen = [], set()
    p = products.get(pid)
    while p is not None and p.parent_id and p.parent_id not in seen:
        seen.add(p.parent_id)
        out.append(p.parent_id)
        p = products.get(p.parent_id)
    return out


def _load_entries(org, items, idx, threat_ids, products):
    from .models import Advisory, AdvisoryAffected
    item_pids = {it.product_id for it in items if it.product_id}
    rel = set(item_pids)
    for pid in item_pids:
        rel.update(_ancestors(pid, products))
    rel.update(p.pk for p in products.values() if p.parent_id in item_pids)
    base = AdvisoryAffected.objects.filter(_advisory_scope_q(org)).select_related('advisory', 'advisory__threat',
                                                                                  'advisory__intel_source')
    if threat_ids is not None:
        base = base.filter(advisory__threat_id__in=list(threat_ids))
    entries = []
    rel = sorted(rel)
    for i in range(0, len(rel), CHUNK):
        for a in base.filter(product_id__in=rel[i:i + CHUNK]):
            entries.append(_entry_from_affected(a, products.get(a.product_id)))
    grams = set()
    for it in items:
        grams |= _ngrams(it.product)
    grams = sorted(g for g in grams if g)
    for i in range(0, len(grams), CHUNK):
        for a in base.filter(product__isnull=True, match_key__in=grams[i:i + CHUNK]):
            entries.append(_entry_from_affected(a, None))
    has_rows = AdvisoryAffected.objects.filter(advisory=OuterRef('pk'))
    local = (Advisory.objects.filter(_advisory_scope_q(org, '')).exclude(product='')
             .filter(~Exists(has_rows)).select_related('threat', 'intel_source').order_by('pk'))
    if threat_ids is not None:
        local = local.filter(threat_id__in=list(threat_ids))
    for adv in local:
        entries.append(_entry_from_advisory(adv, idx))
    # Products the local advisories resolved to (normally already loaded).
    extra = {e.product_id for e in entries if e.product_id and e.product_id not in products}
    if extra:
        products.update(_load_products(extra))
    return entries


# --- evaluation --------------------------------------------------------------------------------------------------

def _relation(entry, item, products):
    """(basis, family_only) or None."""
    if entry.product_id and item.product_id:
        if entry.product_id == item.product_id:
            p = products.get(item.product_id)
            if p is not None and p.kind == 'hardware':
                return 'hardware', False
            if item.fact == 'firmware' or (p is not None and p.kind == 'firmware'):
                return 'firmware', False
            return 'exact', False
        if entry.product_id in _ancestors(item.product_id, products):
            return 'family', False
        if item.product_id in _ancestors(entry.product_id, products):
            return 'family', True
        return None
    if entry.needle and f' {entry.needle} ' in item.padded:
        return 'fuzzy', False
    return None


def _vendor_state(entry, item, products):
    """confirmed / unconfirmed / unspecified / mismatch (118.25 rule, catalog-aware)."""
    from .intel.correlation import _contains, norm
    if not entry.vendor_named:
        return 'unspecified'
    product = products.get(entry.product_id) or products.get(item.product_id)
    if product is not None and entry.product_id:
        if item.manufacturer_id:
            return 'confirmed' if item.manufacturer_id == product.manufacturer_id else 'mismatch'
    if item.manufacturer_name and not norm(item.vendor):
        # The catalog recognized the inventory's manufacturer from its text: the advisory's vendor must be it.
        if (N.manufacturer_key(entry.vendor_text) == N.manufacturer_key(item.manufacturer_name)
                or _contains(item.manufacturer_name, entry.vendor_text)
                or _contains(entry.vendor_text, item.manufacturer_name)):
            return 'confirmed'
        return 'mismatch'
    if norm(item.vendor):
        if _contains(item.vendor, entry.vendor_text) or _contains(entry.vendor_text, item.vendor):
            return 'confirmed'
        if product is not None and _contains(item.vendor, product.manufacturer.name):
            return 'confirmed'
        return 'mismatch'
    if entry.vendor_text and _contains(item.product, entry.vendor_text):
        return 'confirmed'
    return 'unconfirmed'


def _range_text(entry):
    r = entry.ranges
    if isinstance(r, (list, tuple)):
        parts = []
        for x in r:
            if isinstance(x, dict):
                bits = []
                if x.get('introduced') not in (None, '', '0'):
                    bits.append(f">={x['introduced']}")
                if x.get('fixed'):
                    bits.append(f"<{x['fixed']}")
                elif x.get('last_affected'):
                    bits.append(f"<={x['last_affected']}")
                parts.append(', '.join(bits) or '*')
            else:
                parts.append(str(x))
        r = '; '.join(parts)
    r = (r or '').strip()
    if r:
        return r
    return f'< {entry.fixed}' if entry.fixed else 'not given'


@dataclass
class Outcome:
    status: str
    confidence: str
    basis: str
    evidence_state: str
    evidence: str
    lines: list
    verdict: str


def _evaluate(entry, item, rel, vendor, products, patches, now):
    basis, family_only = rel
    product = products.get(entry.product_id) or products.get(item.product_id)
    scheme = getattr(product, 'version_scheme', 'generic') if basis != 'fuzzy' else 'generic'
    vendor_scheme = getattr(product, 'vendor_scheme', '') if basis != 'fuzzy' else ''
    if scheme == 'vendor' and not vendor_scheme:
        scheme = 'generic'
    verdict = V.evaluate(item.version, entry.ranges, fixed=entry.fixed, fixed_builds=entry.fixed_builds,
                         scheme=scheme, vendor_scheme=vendor_scheme,
                         backports=bool(getattr(product, 'backports_fixes', False)) and basis != 'fuzzy')
    adv = entry.advisory
    shown = entry.product_text or adv.product
    lines = [{'kind': 'evidence', 'text': f'{item.label}: product "{item.product}" matches "{shown}" '
                                          f'({dict(_BASIS_LABELS).get(basis, basis)}).', 'url': item.url}]
    bits = [f'{item.label}: product "{item.product}" matches "{shown}"', f'version {item.version or "not recorded"}',
            f'affected versions {_range_text(entry)}']
    lines.append({'kind': 'evidence', 'text': f'Installed version: {item.version or "not recorded"}; affected '
                                              f'versions: {_range_text(entry)}. {verdict.reason}', 'url': ''})
    caps = []
    if basis == 'fuzzy':
        caps.append('the product is matched by name only (not identified in the catalog), so it cannot confirm')
    if family_only:
        caps.append('the inventory names only the product family, so the exact product must be verified')
    if vendor == 'unconfirmed':
        bits.append(f'vendor "{entry.vendor_text}" not confirmed by the inventory')
        caps.append(f'the vendor "{entry.vendor_text}" is not confirmed by the inventory')
    elif vendor == 'unspecified':
        bits.append('the advisory names no vendor, so a name match cannot confirm it')
        caps.append('the advisory names no vendor, so a name match cannot confirm it')
    if item.stale:
        bits.append('inventory data is stale or its source is disconnected')
        caps.append('the inventory evidence is stale or its source is disconnected')
    if item.conflicting:
        caps.append('sources disagree on the installed version')
    if entry.components:
        caps.append('affected components are not documented: ' + ', '.join(entry.components[:5]))
    if entry.configurations:
        caps.append('configuration prerequisites are not documented: ' + ', '.join(entry.configurations[:5]))
    # Security updates (spec 10.09): installed update or one superseding it is the fix.
    patch = patches.get(('asset', item.asset_id)) if item.asset_id else None
    if patch is None and item.identity_id:
        patch = patches.get(('identity', item.identity_id))
    fix_installed = update_missing = False
    if entry.updates:
        if patch and (patch['installed'] or patch['missing']):
            fix_installed = any(LC.fix_installed(u, patch['installed'], graph=patches.get('_graph'))
                                for u in entry.updates)
            update_missing = not fix_installed and any(N.normalize_update_id(u) in patch['missing']
                                                       for u in entry.updates)
            if fix_installed:
                lines.append({'kind': 'evidence', 'text': 'An applicable security update ('
                              + ', '.join(entry.updates[:5]) + ') or one superseding it is installed.', 'url': ''})
            elif update_missing:
                lines.append({'kind': 'evidence', 'text': 'The applicable security update ('
                              + ', '.join(entry.updates[:5]) + ') is reported missing.', 'url': ''})
        else:
            lines.append({'kind': 'missing', 'text': 'Applicable security update could not be verified ('
                          + ', '.join(entry.updates[:5]) + ').', 'url': ''})
    stale = item.stale or bool(patch and patch.get('stale') and fix_installed)
    if fix_installed and verdict.state != V.NOT_AFFECTED:
        status = C.INTEL_REMEDIATED if not stale else C.INTEL_REQUIRES_VERIFICATION
        conf = 'high' if not stale else 'low'
    elif verdict.state == V.AFFECTED:
        everything = verdict.reason.startswith('Every version')
        unverified_update = bool(entry.updates) and everything and not update_missing
        if unverified_update:
            caps.append('the advisory gives no version boundary and the security update status is unknown')
        if (basis in CONFIRMING_BASES and not family_only and vendor == 'confirmed' and not item.stale
                and not item.conflicting and not entry.components and not entry.configurations
                and not unverified_update):
            status, conf = C.INTEL_CONFIRMED_AFFECTED, 'high'
        else:
            status, conf = C.INTEL_POTENTIALLY_AFFECTED, 'low' if item.stale else 'medium'
    elif verdict.state == V.NOT_AFFECTED:
        if item.stale:
            status, conf = C.INTEL_REQUIRES_VERIFICATION, 'low'
        else:
            status = C.INTEL_NOT_AFFECTED
            conf = 'high' if vendor == 'confirmed' and basis != 'fuzzy' else 'medium'
    else:
        if verdict.reason.startswith('No version'):
            status = C.INTEL_VERSION_UNKNOWN
        elif 'no affected range or fixed version' in verdict.reason:
            status = C.INTEL_PATCH_STATUS_UNKNOWN
        else:
            status = C.INTEL_REQUIRES_VERIFICATION
        conf = 'low'
    for c in caps:
        lines.append({'kind': 'context', 'text': c[0].upper() + c[1:] + '.', 'url': ''})
    if item.conflicting:
        state = 'conflicting'
    elif item.stale:
        state = 'stale'
    elif status in C.INTEL_UNCERTAIN_STATUSES or basis == 'fuzzy' or (
            status == C.INTEL_POTENTIALLY_AFFECTED and caps):
        state = 'insufficient'
    else:
        state = 'sufficient'
    return Outcome(status, conf, basis, state, '; '.join(bits) + '.', lines, verdict.state)


_BASIS_LABELS = (('exact', 'same catalog product'), ('family', 'product family'), ('hardware', 'hardware model'),
                 ('firmware', 'firmware'), ('fuzzy', 'name match only'), ('industry', 'customer industry'),
                 ('region', 'customer region'))


# --- context: exposure, safeguards, responsibility, freshness ------------------------------------------------------

def _controls(org, service_ids):
    from .models import ControlAssessment
    rows = (ControlAssessment.objects.filter(organization=org)
            .filter(Q(external_service_id__in=list(service_ids)) | Q(scope_kind='customer',
                                                                     control__category__in=NONCVE_SAFEGUARD_CATEGORIES))
            .select_related('control').only('state', 'external_service_id', 'scope_kind', 'control__title',
                                            'control__category', 'provenance'))
    by_service, customer = {}, []
    for ca in rows:
        if ca.external_service_id:
            by_service.setdefault(ca.external_service_id, []).append(ca)
        else:
            customer.append(ca)
    return by_service, customer


def _state_label(state):
    return dict(C.CONTROL_STATE_LABELS).get(state, state)


def _service_context(svc, controls, now):
    """(exposure, safeguards, lines) of an external service."""
    lines, safeguards = [], []
    exposure = 'unknown'
    if svc is not None:
        restricted = bool(svc.approved_source_networks or (svc.permitted_countries and svc.permitted_countries
                                                            != ['*']))
        if svc.exposure == C.EXPOSURE_INTERNET_FACING:
            exposure = 'restricted' if restricted else 'internet_facing'
            lines.append({'kind': 'context', 'text': f'{svc.name} is documented as an internet-facing service'
                          + (' with access restricted to approved networks or countries.' if restricted
                             else ' with no documented access restriction.'), 'url': ''})
        elif svc.exposure in (C.EXPOSURE_PARTNER, C.EXPOSURE_REMOTE_ACCESS):
            exposure = 'restricted'
            lines.append({'kind': 'context', 'text': f'{svc.name} is reachable only through partner networks or '
                          'remote access (restricted).', 'url': ''})
        else:
            exposure = 'internal'
            lines.append({'kind': 'context', 'text': f'{svc.name} is documented as not internet-facing.', 'url': ''})
        waf_ok = False
        for ca in controls:
            if ca.state in EFFECTIVE_CONTROL_STATES:
                safeguards.append({'name': ca.control.title, 'state': ca.state, 'scope': f'service:{svc.pk}'})
                if 'web application firewall' in ca.control.title.lower() and ca.state == C.VERIFIED_EFFECTIVE:
                    waf_ok = True
        for label, value in (('WAF', svc.waf), ('Reverse proxy', svc.reverse_proxy)):
            if value:
                safeguards.append({'name': f'{label}: {value}'[:200], 'state': 'documented',
                                   'scope': f'service:{svc.pk}'})
        if exposure in ('internet_facing', 'restricted') and not waf_ok:
            lines.append({'kind': 'missing', 'text': 'No verified WAF protection recorded.', 'url': ''})
        crit = svc.get_criticality_display() if svc.criticality else 'not recorded'
        lines.append({'kind': 'context', 'text': f'Business importance of {svc.name}: {crit}.', 'url': ''})
        if svc.support_status and svc.support_status != 'unknown':
            lines.append({'kind': 'context', 'text': f'Documented support status: {svc.support_status}.', 'url': ''})
    for s in safeguards:
        lines.append({'kind': 'safeguard', 'text': f'{s["name"]} ({_state_label(s["state"])}): listed as context, '
                      'never as a remediation.', 'url': ''})
    return exposure, safeguards, lines


def _responsible(item, svc, assets):
    if svc is not None:
        who = []
        if svc.responsible_technician_id:
            u = svc.responsible_technician
            who.append(u.get_full_name() or u.get_username())
        if svc.technical_owner_id:
            who.append(str(svc.technical_owner))
        if who:
            return f'Responsible for remediation: {", ".join(who)} ({svc.get_patch_responsibility_display().lower()} '\
                   'patch responsibility).'
        if svc.patch_responsibility and svc.patch_responsibility != 'unknown':
            return f'Patch responsibility: {svc.get_patch_responsibility_display()}; no named technician recorded.'
    a = assets.get(item.asset_id) if item.asset_id else None
    if a is not None and a.primary_contact_id:
        return f'Primary contact of {a.name}: {a.primary_contact}.'
    return None


def _threat_lines(threat, adv):
    lines = []
    if threat is None:
        return lines
    if threat.kev_listed:
        lines.append({'kind': 'context', 'text': 'Exploitation in the wild is reported (CISA Known Exploited '
                      'Vulnerabilities).', 'url': ''})
    elif threat.exploitation_status in ('active', 'widespread') or adv.exploited:
        lines.append({'kind': 'context', 'text': 'Exploitation in the wild is reported.', 'url': ''})
    elif threat.exploitation_status == 'poc':
        lines.append({'kind': 'context', 'text': 'A public proof of concept exists; no exploitation reported.',
                      'url': ''})
    else:
        lines.append({'kind': 'context', 'text': 'No exploitation in the wild is reported by the sources.',
                      'url': ''})
    if threat.kev_ransomware == 'known':
        lines.append({'kind': 'context', 'text': 'Known to be used in ransomware campaigns.', 'url': ''})
    if threat.epss_probability is not None:
        lines.append({'kind': 'context', 'text': f'EPSS exploitation probability {threat.epss_probability:.1%}'
                      + (f' (percentile {threat.epss_percentile:.0%}).' if threat.epss_percentile is not None
                         else '.'), 'url': ''})
    return lines


def _source_line(adv):
    src = adv.intel_source.label if getattr(adv, 'intel_source_id', None) and adv.intel_source else \
        adv.get_source_display()
    url = adv.raw_ref or (adv.references[0] if adv.references else '')
    return {'kind': 'source', 'text': f'Source: {src}, advisory {adv.key}' + (f' (revision {adv.revision})'
                                                                              if adv.revision else '') + '.',
            'url': url}


def _verify_lines(status, entry, item, outcome, svc):
    out = []
    if status == C.INTEL_CONFIRMED_AFFECTED:
        out.append('Apply the vendor fix or mitigation and record the verification; a confirmed vulnerability is '
                   'not a confirmed compromise.')
        return out
    if status in (C.INTEL_NOT_AFFECTED, C.INTEL_REMEDIATED):
        return out
    what = []
    if item.fact == 'os' or entry.platform or (outcome.basis == 'family'):
        what.append('the applicable operating system build')
    elif not item.version:
        what.append(f'the installed version of {item.product}')
    if entry.components or entry.configurations:
        what.append('the component requirements')
    if entry.updates or outcome.verdict == V.AFFECTED:
        what.append('the vendor security update status')
    if item.stale:
        what.append('the current inventory (the source is stale or disconnected)')
    if item.conflicting:
        what.append('which reported version is correct')
    if outcome.basis == 'fuzzy':
        what.append('that the installed product is the affected one')
    if not what:
        what.append('the installed version and the vendor security update status')
    out.append('Verify ' + ', '.join(what[:-1]) + (' and ' if len(what) > 1 else '') + what[-1] + '.')
    return out


# --- correlation -------------------------------------------------------------------------------------------------

def _profile_keys(org):
    from .models import BusinessProfile
    bp = BusinessProfile.objects.filter(organization=org).select_related('industry_template').first()
    industries, regions = set(), set()
    if bp is not None:
        t = bp.industry_template
        if t is not None:
            industries |= {N.norm(getattr(t, 'name', '')), N.norm(getattr(t, 'key', ''))}
        regions |= {N.norm(r) for r in (bp.operating_regions or [])}
        regions |= {N.norm(c) for c in (bp.application_access_countries or []) + (bp.employee_access_countries or [])}
    return {x for x in industries if x}, {x for x in regions if x}


def _overlap(theirs, ours):
    for t in theirs or ():
        nt = N.norm(t)
        if not nt:
            continue
        for o in ours:
            if nt == o or f' {o} ' in f' {nt} ' or f' {nt} ' in f' {o} ':
                return t
    return None


def _noncve_threats(threat_ids, now):
    from .models import Advisory, Threat
    qs = Threat.objects.exclude(kind='vulnerability').filter(rejected=False, withdrawn=False, merged_into__isnull=True)
    if threat_ids is not None:
        qs = qs.filter(pk__in=list(threat_ids))
    else:
        qs = qs.filter(Q(last_material_change_at__gte=now - timedelta(days=NONCVE_WINDOW_DAYS))
                       | Q(last_material_change_at__isnull=True, first_seen_at__gte=now - timedelta(
                           days=NONCVE_WINDOW_DAYS)))
    threats = [t for t in qs.only('pk', 'kind', 'title', 'industries', 'regions', 'canonical_key')
               if t.industries or t.regions]
    first = {}
    for tid, aid in (Advisory.objects.filter(threat_id__in=[t.pk for t in threats], is_active=True)
                     .order_by('pk').values_list('threat_id', 'pk')):
        first.setdefault(tid, aid)
    return [(t, first[t.pk]) for t in threats if t.pk in first]


def correlate_customer(org, *, threat_ids=None, now=None):
    """Re-derive the customer's matches (see the module docstring)."""
    from assets.models import Asset

    from .catalog import resolver
    from .models import Advisory, PatchSupersedence
    now = now or timezone.now()
    threat_ids = set(threat_ids) if threat_ids is not None else None
    idx = resolver.get_index()
    services, asset_service = _service_scopes(org)
    items, patches, mode = _load_items(org, now, services, asset_service)
    _resolve_items(items, idx)
    products = _load_products({it.product_id for it in items})
    entries = _load_entries(org, items, idx, threat_ids, products) if items else []
    if any(e.updates for e in entries) and patches:
        graph = {}
        for newer, older in PatchSupersedence.objects.values_list('update_id', 'supersedes_id'):
            graph.setdefault(N.normalize_update_id(older), set()).add(N.normalize_update_id(newer))
        patches['_graph'] = graph
    noncve = _noncve_threats(threat_ids, now)
    industries, regions = _profile_keys(org) if noncve else (set(), set())

    # Evaluate every (entry, item) pair related by product; keep the strongest per (threat, item).
    results = {}
    for e in entries:
        adv = e.advisory
        threat = adv.threat
        if threat is None:
            continue
        gone = bool(threat.rejected or threat.withdrawn)
        if adv.status in ('rejected', 'withdrawn') and not gone:
            continue
        for it in items:
            rel = _relation(e, it, products)
            if rel is None:
                continue
            vendor = _vendor_state(e, it, products)
            if vendor == 'mismatch':
                continue
            out = _evaluate(e, it, rel, vendor, products, patches, now)
            if threat.kind != 'vulnerability' and out.status in (C.INTEL_CONFIRMED_AFFECTED,
                                                                  C.INTEL_POTENTIALLY_AFFECTED):
                out.status, out.confidence, out.evidence_state = C.INTEL_REQUIRES_VERIFICATION, 'low', 'insufficient'
                out.lines.append({'kind': 'context', 'text': 'Using the targeted product does not mean the customer '
                                  'is compromised; verify the safeguards and consider awareness actions.', 'url': ''})
            if gone:
                out.status = INTEL_WITHDRAWN
                out.evidence = f'{out.evidence} The threat was rejected or withdrawn.'
            key = (threat.pk, it.key)
            prev = results.get(key)
            if prev is None or status_rank(out.status) < status_rank(prev[2].status):
                others = (prev[3] + [prev[0].advisory]) if prev else []
                results[key] = (e, it, out, others)
            else:
                prev[3].append(adv)

    # Non-CVE threats targeting the customer's industry or region (spec 11.18 / 11.19).
    profile_hits = []
    for t, adv_id in noncve:
        hit = _overlap(t.industries, industries)
        basis = 'industry'
        if hit is None:
            hit, basis = _overlap(t.regions, regions), 'region'
        if hit is not None:
            profile_hits.append((t, adv_id, basis, hit))
    adv_map = {}
    if profile_hits:
        adv_map = {a.pk: a for a in Advisory.objects.filter(pk__in=[h[1] for h in profile_hits])
                   .select_related('threat', 'intel_source')}

    assets = {}
    asset_ids = {it.asset_id for _e, it, _o, _x in results.values() if it.asset_id}
    if asset_ids:
        assets = {a.pk: a for a in Asset.objects.filter(organization=org, pk__in=asset_ids)
                  .select_related('primary_contact')}
    svc_ids = {it.service_id for _e, it, _o, _x in results.values() if it.service_id}
    by_service, customer_controls = _controls(org, svc_ids) if (results or profile_hits) else ({}, [])
    customer_safeguards = [{'name': ca.control.title, 'state': ca.state, 'scope': 'customer'}
                           for ca in customer_controls if ca.state in EFFECTIVE_CONTROL_STATES]
    customer_missing = [ca.control.title for ca in customer_controls
                        if ca.state in (C.MISSING, C.UNKNOWN, C.STALE, C.FAILED, C.MISCONFIGURED)]

    # Operating systems documented on each service's assets (spec 10.37: the platform beside the matched product).
    service_os = {}
    for it in items:
        if it.service_id and it.fact == 'os':
            service_os.setdefault(it.service_id, []).append(f'{it.product} {it.version}'.strip())
    wanted = {}
    for (tid, ikey), (e, it, out, others) in results.items():
        adv = e.advisory
        svc = services.get(it.service_id)
        exposure, safeguards, ctx_lines = _service_context(svc, by_service.get(it.service_id, []), now)
        lines = list(out.lines)
        platform = [x for x in service_os.get(it.service_id, ()) if it.fact != 'os']
        if platform:
            lines.append({'kind': 'evidence', 'text': 'Documented on the same service: '
                          + ', '.join(sorted(set(platform))[:5]) + '.', 'url': it.url})
        src_label = it.source_label or it.source
        lines.append({'kind': 'context', 'text': f'Most recent inventory synchronization ({src_label}) was '
                      f'{_ago(now, it.synced_at)}.', 'url': ''})
        lines += ctx_lines
        lines += _threat_lines(adv.threat, adv)
        product = products.get(it.product_id)
        if product is not None:
            state = LC.lifecycle_state(product, now.date())
            lines.append({'kind': 'context', 'text': f'{product.name} support: {LC.LIFECYCLE_LABELS[state]}.',
                          'url': ''})
        if adv.threat.kind != 'vulnerability':
            safeguards = safeguards + customer_safeguards
            for s in customer_safeguards:
                lines.append({'kind': 'safeguard', 'text': f'{s["name"]} ({_state_label(s["state"])}): context only.',
                              'url': ''})
            for name in customer_missing[:8]:
                lines.append({'kind': 'missing', 'text': f'{name}: not documented as effective.', 'url': ''})
        resp = _responsible(it, svc, assets)
        lines.append({'kind': 'responsible', 'text': resp or 'No responsible technician or owner is recorded.',
                      'url': ''})
        for v in _verify_lines(out.status, e, it, out, svc):
            lines.append({'kind': 'verify', 'text': v, 'url': ''})
        lines.append(_source_line(adv))
        for o in {x.pk: x for x in others if x.pk != adv.pk}.values():
            lines.append(_source_line(o))
        wanted[(tid, ikey)] = dict(
            advisory=adv, item=it, out=out, exposure=exposure, safeguards=safeguards[:20],
            explanation=lines[:MAX_EXPLANATION_LINES])
    for t, adv_id, basis, hit in profile_hits:
        adv = adv_map.get(adv_id)
        if adv is None:
            continue
        key = f'customer:{basis}'
        it = Item(key=key, kind='customer', label=f'Customer {basis}: {hit}'[:300], vendor='', product=str(hit),
                  version='', source='documentation', source_label='Business risk profile', scope=None,
                  category=NONCVE_CATEGORY.get(t.kind, C.MONITORING),
                  url=_url('threat_exposure:profile', org.pk) if basis else '')
        text = (f'The threat targets the {basis} "{hit}" recorded in the customer\'s business risk profile. '
                'This does not mean the customer is affected or compromised.')
        lines = [{'kind': 'evidence', 'text': text, 'url': it.url}]
        lines += [{'kind': 'safeguard', 'text': f'{s["name"]} ({_state_label(s["state"])}): context only.', 'url': ''}
                  for s in customer_safeguards]
        lines += [{'kind': 'missing', 'text': f'{n}: not documented as effective.', 'url': ''}
                  for n in customer_missing[:8]]
        lines.append({'kind': 'verify', 'text': 'Review the documented safeguards and consider an awareness or '
                      'verification action with the customer.', 'url': ''})
        lines.append(_source_line(adv))
        out = Outcome(C.INTEL_REQUIRES_VERIFICATION, 'low', basis, 'insufficient', text, lines, V.UNKNOWN)
        wanted[(t.pk, key)] = dict(advisory=adv, item=it, out=out, exposure='unknown',
                                   safeguards=customer_safeguards[:20], explanation=lines[:MAX_EXPLANATION_LINES])
    _add_scanner_evidence(org, wanted, threat_ids, now, asset_service, services)
    return _write(org, wanted, threat_ids, now)


def _scanner_findings(org, threat_ids):
    """{threat: [ScannerFinding]} of the customer's open findings naming a
    CVE threat (two queries; bounded)."""
    from .models import ScannerFinding, Threat
    rows = list(ScannerFinding.objects.filter(organization=org, state='open').exclude(cve_ids=[])
                .order_by('pk')[:MAX_SCANNER_FINDINGS])
    by_cve = {}
    for f in rows:
        for cve in f.cve_ids or ():
            if isinstance(cve, str):
                by_cve.setdefault(cve.upper(), []).append(f)
    if not by_cve:
        return {}
    out = {}
    keys = list(by_cve)
    for i in range(0, len(keys), CHUNK):
        qs = Threat.objects.filter(canonical_key__in=keys[i:i + CHUNK], kind='vulnerability', merged_into__isnull=True)
        if threat_ids is not None:
            qs = qs.filter(pk__in=list(threat_ids))
        for t in qs:
            out[t] = by_cve[t.canonical_key]
    return out


def _primary_advisories(threats):
    from .models import Advisory
    out = {}
    for adv in (Advisory.objects.filter(threat__in=list(threats)).exclude(status__in=('rejected', 'withdrawn'))
                .select_related('intel_source', 'threat').order_by('intel_source__priority', 'pk')):
        out.setdefault(adv.threat_id, adv)
    return out


def _finding_line(f, now):
    where = f.host + (f' port {f.port}' if f.port else '')
    return {'kind': 'evidence', 'text': (f'Vulnerability scanner ({f.scanner or "import"}) reported "{f.title}" '
                                         f'(check {f.check_id}) on {where}, last seen {_ago(now, f.last_seen_at)}.')
            [:500], 'url': _url('threat_exposure:ti_import_findings')}


_SCANNER_UPGRADABLE = (C.INTEL_VERSION_UNKNOWN, C.INTEL_PATCH_STATUS_UNKNOWN, C.INTEL_REQUIRES_VERIFICATION,
                       C.INTEL_NOT_AFFECTED)


def _apply_finding_to(w, f, now, fresh_after):
    """A scanner finding on an asset that inventory already matches: add its line and, when it is recent,
    upgrade a weak or contradicted outcome."""
    w['explanation'] = ([w['explanation'][0]] if w['explanation'] else []) + [_finding_line(f, now)] \
        + w['explanation'][1:]
    w['explanation'] = w['explanation'][:MAX_EXPLANATION_LINES]
    out = w['out']
    if f.last_seen_at >= fresh_after and out.status in _SCANNER_UPGRADABLE:
        # The scanner contradicts or completes the inventory: never "not affected" now.
        out.status, out.confidence, out.evidence_state = C.INTEL_POTENTIALLY_AFFECTED, 'medium', \
            'conflicting' if out.status == C.INTEL_NOT_AFFECTED else 'sufficient'
        out.evidence = (f'{out.evidence} A vulnerability scanner reports this CVE on the asset.'
                        ).strip()[:2000]


def _scanner_only_lines(threat, adv, rows, now, services, sid):
    """(explanation lines, exposure) of a scanner-only entry; `rows` are newest first."""
    f = rows[0]
    lines = [_finding_line(r, now) for r in rows[:5]]
    lines.append({'kind': 'context', 'text': 'A scanner result is strong evidence but not a confirmation: '
                  'verify the installed version on the host.', 'url': ''})
    lines += _threat_lines(threat, adv)
    svc = services.get(sid) if sid else None
    exposure = 'unknown'
    if svc is not None:
        exposure, _sg, ctx_lines = _service_context(svc, [], now)
        lines += ctx_lines
    if f.solution:
        lines.append({'kind': 'verify', 'text': f'Scanner solution: {f.solution}'[:500], 'url': ''})
    lines.append({'kind': 'verify', 'text': 'Confirm the finding on the host and apply the vendor fix, or '
                  'record a technician decision.', 'url': ''})
    lines.append(_source_line(adv))
    return lines, exposure


def _scanner_only_entry(threat, adv, host_key, rows, now, fresh_after, asset_service, services):
    """The `wanted` entry of a scanner finding no inventory item matched."""
    rows.sort(key=lambda r: r.last_seen_at, reverse=True)
    f = rows[0]
    if f.asset_id:
        scope, category, sid = _scope_for_asset(f.asset_id, asset_service)
    else:
        scope, category, sid = None, C.ENDPOINT, None
    it = Item(key=host_key, kind='asset' if f.asset_id else 'inventory', label=f'{f.host} (scanner)'[:300],
              vendor='', product=f.title[:300], version='', source='integration',
              source_label=f'Scanner import ({f.scanner or "file"})', synced_at=f.last_seen_at,
              scope=scope, category=category, service_id=sid, asset_id=f.asset_id,
              url=_url('threat_exposure:ti_import_findings'))
    fresh = f.last_seen_at >= fresh_after
    status = C.INTEL_POTENTIALLY_AFFECTED if fresh else C.INTEL_REQUIRES_VERIFICATION
    evidence = (f'A vulnerability scanner reports {threat.canonical_key} on {f.host}.' if fresh else
                f'A vulnerability scanner reported {threat.canonical_key} on {f.host} more than '
                f'{SCANNER_FRESH_DAYS} days ago.')
    lines, exposure = _scanner_only_lines(threat, adv, rows, now, services, sid)
    out = Outcome(status, 'medium' if fresh else 'low', 'scanner', 'sufficient' if fresh else 'stale',
                  evidence, lines, V.UNKNOWN)
    return dict(advisory=adv, item=it, out=out, exposure=exposure, safeguards=[],
                explanation=lines[:MAX_EXPLANATION_LINES])


def _keys_by_asset(wanted):
    by_asset = {}
    for key, w in wanted.items():
        if w['item'].asset_id:
            by_asset.setdefault((key[0], w['item'].asset_id), []).append(key)
    return by_asset


def _add_scanner_evidence(org, wanted, threat_ids, now, asset_service, services):
    """119.23: open scanner findings as correlation evidence (see the module
    docstring). Changes `wanted` in place."""
    found = _scanner_findings(org, threat_ids)
    if not found:
        return
    advs = _primary_advisories(found)
    fresh_after = now - timedelta(days=SCANNER_FRESH_DAYS)
    by_asset = _keys_by_asset(wanted)
    for threat, findings in found.items():
        adv = advs.get(threat.pk)
        if adv is None:
            continue
        own = {}
        for f in findings:
            keys = by_asset.get((threat.pk, f.asset_id)) if f.asset_id else None
            if keys:
                for k in keys:
                    _apply_finding_to(wanted[k], f, now, fresh_after)
                continue
            host_key = f'scanner:{f.asset_id}' if f.asset_id else 'scanner:' + FPS.fingerprint('scanner-host', f.host)
            own.setdefault(host_key, []).append(f)
        for host_key, rows in own.items():
            wanted[(threat.pk, host_key)] = _scanner_only_entry(threat, adv, host_key, rows, now, fresh_after,
                                                                asset_service, services)


def _write(org, wanted, threat_ids, now):
    from .models import AdvisoryMatch
    qs = AdvisoryMatch.objects.filter(organization=org)
    if threat_ids is not None:
        qs = qs.filter(threat_id__in=list(threat_ids))
    existing = {(m.threat_id, m.match_key): m for m in qs}
    # SHA-1 -> SHA-256 transition (inventory.fingerprints): a match stored under an earlier key of the same
    # inventory item keeps its row (manual status, dismissal, finding, first seen) and takes the new key; when
    # both rows exist, the people's decisions are copied onto the new one and the old one is retired below.
    rekeyed, carried_rows = [], []
    for key, w in wanted.items():
        for lk in getattr(w['item'], 'legacy_keys', ()):
            lkey = (key[0], lk)
            old = existing.get(lkey)
            if old is None or lkey in wanted:
                continue
            new = existing.get(key)
            if new is None:
                existing.pop(lkey)
                old.legacy_match_key, old.match_key = old.match_key, key[1][:80]
                existing[key] = old
                rekeyed.append(old)
            elif FPS.carry_match_decisions(old, new):
                carried_rows.append(new)
    retired_pool = {}
    for (tid, _k), m in existing.items():
        if (tid, _k) not in wanted and m.manual_status:
            retired_pool.setdefault((tid, m.scope_id, m.detected_version), m)
    created = updated = retired = 0
    changed = False
    new_rows, upd_rows, obs_links = [], [], {}
    engine_fields = ('status', 'scope_id', 'is_current', 'category', 'evidence_state', 'exposure')
    for key, w in wanted.items():
        it, out, adv = w['item'], w['out'], w['advisory']
        version = (it.version or '')[:120]
        fields = dict(
            inventory_kind=it.kind, external_service_id=it.service_id, asset_id=it.asset_id,
            rmm_software_id=it.software_id, inventory_label=it.label[:300], vendor_seen=(it.vendor or '')[:200],
            product_seen=(it.product or '')[:300], detected_version=version, scope_id=it.scope or '',
            category=it.category, computed_status=out.status, confidence=out.confidence,
            evidence=out.evidence[:2000], source='rmm' if it.source == 'rmm' else (
                'integration' if it.source == 'integration' else 'documentation'),
            source_synced_at=it.synced_at, source_connected=it.connected, last_correlated_at=now, is_current=True,
            product_id=it.product_id, match_basis=out.basis if out.basis != 'exact' or it.product_id else 'fuzzy',
            evidence_state=out.evidence_state, explanation=w['explanation'], exposure=w['exposure'],
            safeguards=w['safeguards'])
        m = existing.get(key)
        if m is None:
            m = AdvisoryMatch(organization=org, advisory=adv, threat_id=key[0], match_key=key[1][:80], **fields)
            carried = retired_pool.get((key[0], fields['scope_id'], version))
            if carried is not None and out.status != INTEL_WITHDRAWN:
                for f in ('manual_status', 'manual_note', 'manual_version', 'manual_by_id', 'manual_at'):
                    setattr(m, f, getattr(carried, f))
            m.status = out.status if out.status == INTEL_WITHDRAWN else (m.manual_status or out.status)
            new_rows.append(m)
            created += 1
            changed = True
            obs_links[key] = it.observation_ids
            continue
        before = tuple(getattr(m, f) for f in engine_fields)
        if m.manual_status and m.manual_version != version:
            m.manual_status, m.manual_note = '', f'{m.manual_note} (cleared: version changed)'.strip()[:2000]
        for k, v in fields.items():
            setattr(m, k, v)
        m.advisory_id = adv.pk
        m.status = out.status if out.status == INTEL_WITHDRAWN else (m.manual_status or out.status)
        upd_rows.append(m)
        updated += 1
        obs_links[key] = it.observation_ids
        if before != tuple(getattr(m, f) for f in engine_fields):
            changed = True
    gone = [m.pk for k, m in existing.items() if k not in wanted and m.is_current]
    update_fields = ['advisory', 'inventory_kind', 'external_service', 'asset', 'rmm_software_id', 'inventory_label',
                     'vendor_seen', 'product_seen', 'detected_version', 'scope_id', 'category', 'computed_status',
                     'status', 'confidence', 'evidence', 'source', 'source_synced_at', 'source_connected',
                     'last_correlated_at', 'is_current', 'product', 'match_basis', 'evidence_state', 'explanation',
                     'exposure', 'safeguards', 'manual_status', 'manual_note', 'updated_at']
    with transaction.atomic():
        if rekeyed:
            AdvisoryMatch.objects.bulk_update(rekeyed, ['match_key', 'legacy_match_key'], batch_size=CHUNK)
        if carried_rows:
            AdvisoryMatch.objects.bulk_update(
                carried_rows, [f.removesuffix('_id') for f in FPS.MANUAL_FIELDS + FPS.DISMISS_FIELDS]
                + ['finding', 'first_seen_at'],
                batch_size=CHUNK)
        if new_rows:
            AdvisoryMatch.objects.bulk_create(new_rows, batch_size=CHUNK)
        for m in upd_rows:
            m.updated_at = now
        if upd_rows:
            AdvisoryMatch.objects.bulk_update(upd_rows, update_fields, batch_size=CHUNK)
        if gone:
            AdvisoryMatch.objects.filter(pk__in=gone).update(is_current=False, last_correlated_at=now)
            retired = len(gone)
            changed = True
        _link_observations(org, obs_links, threat_ids)
    if changed:
        from . import ti_cache
        ti_cache.bump('correlation')   # 119.29: cached dashboard results reflect the new matches at once
    return {'created': created, 'updated': updated, 'retired': retired, 'changed': changed,
            'matches': len(wanted)}


def _link_observations(org, obs_links, threat_ids):
    """The M2M evidence links of the written matches (one delete and one bulk insert)."""
    from .models import AdvisoryMatch
    if not obs_links:
        return
    through = AdvisoryMatch.inventory_observations.through
    qs = AdvisoryMatch.objects.filter(organization=org, is_current=True)
    if threat_ids is not None:
        qs = qs.filter(threat_id__in=list(threat_ids))
    ids = {(t, k): pk for pk, t, k in qs.values_list('pk', 'threat_id', 'match_key')}
    rows, pks = [], []
    for key, obs in obs_links.items():
        pk = ids.get((key[0], key[1][:80]))
        if pk is None:
            continue
        pks.append(pk)
        rows += [through(advisorymatch_id=pk, inventoryobservation_id=o) for o in obs]
    if pks:
        through.objects.filter(advisorymatch_id__in=pks).delete()
    if rows:
        through.objects.bulk_create(rows, ignore_conflicts=True, batch_size=CHUNK)


# --- candidates for a threat-driven reassessment ---------------------------------------------------------------------

def _family_customers(pids):
    """Customers with a current observation of the advisory's product, its family members below it or the
    families above it."""
    from .models import InventoryObservation, Product
    out = set()
    fam = set(pids)
    frontier = set(pids)
    for _d in range(3):
        frontier = set(Product.objects.filter(parent_id__in=frontier).values_list('pk', flat=True)) - fam
        if not frontier:
            break
        fam |= frontier
    fam |= set(Product.objects.filter(pk__in=pids, parent__isnull=False).values_list('parent_id', flat=True))
    fam = sorted(fam)
    for i in range(0, len(fam), CHUNK):
        out |= set(InventoryObservation.objects.filter(is_current=True, product_id__in=fam[i:i + CHUNK])
                   .values_list('organization_id', flat=True).distinct())
    return out


def _scanner_customers(threat_ids):
    """119.23: customers with an open scanner finding naming one of the CVEs (bounded scan of the open findings)."""
    from .models import Threat
    out = set()
    cves = set(Threat.objects.filter(pk__in=threat_ids, kind='vulnerability').values_list('canonical_key', flat=True))
    if cves:
        from .models import ScannerFinding
        for org_id, ids in (ScannerFinding.objects.filter(state='open').exclude(cve_ids=[])
                            .values_list('organization_id', 'cve_ids')[:MAX_SCANNER_FINDINGS]):
            if any(isinstance(c, str) and c.upper() in cves for c in ids or ()):
                out.add(org_id)
    return out


def candidate_customer_ids(threat_ids):
    """Customers that may be affected by `threat_ids` (see the module docstring)."""
    from core.models import Organization

    from .models import AdvisoryAffected, AdvisoryMatch, InventoryObservation, Threat
    threat_ids = list(threat_ids or ())
    if not threat_ids:
        return set()
    out = set(AdvisoryMatch.objects.filter(threat_id__in=threat_ids).values_list('organization_id', flat=True)
              .distinct())
    pids = set(AdvisoryAffected.objects.filter(advisory__threat_id__in=threat_ids, product__isnull=False)
               .values_list('product_id', flat=True))
    if pids:
        out |= _family_customers(pids)
    out |= _scanner_customers(threat_ids)
    # Products named only by text (unresolved, or local advisories): every customer whose inventory is not
    # identified for them may still match by name; customers without inventory observations use the 118.25 reads.
    by_name = AdvisoryAffected.objects.filter(advisory__threat_id__in=threat_ids, product__isnull=True).exists()
    local = Threat.objects.filter(pk__in=threat_ids, advisories__affected_products__isnull=True,
                                  advisories__is_active=True).exclude(advisories__product='').exists()
    noncve = Threat.objects.filter(pk__in=threat_ids).exclude(kind='vulnerability').exists()
    if by_name or local or noncve:
        out |= set(Organization.objects.filter(is_active=True).values_list('pk', flat=True))
    else:
        with_inv = set(InventoryObservation.objects.filter(is_current=True)
                       .values_list('organization_id', flat=True).distinct())
        out |= set(Organization.objects.filter(is_active=True).exclude(pk__in=with_inv)
                   .values_list('pk', flat=True))
    return out


def explanation_text(match):
    """The stored explanation as plain text, one line per entry."""
    labels = {'evidence': 'Evidence', 'context': 'Context', 'safeguard': 'Safeguard', 'missing': 'Missing',
              'verify': 'Verify', 'responsible': 'Responsible', 'source': 'Source'}
    return '\n'.join(f'{labels.get(x.get("kind"), "Note")}: {x.get("text", "")}' for x in (match.explanation or [])
                     if isinstance(x, dict))
