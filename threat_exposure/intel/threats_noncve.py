"""Non-CVE threat records (119.8; spec sections 8 and 11): campaigns,
ransomware, phishing, BEC, identity attacks, supply-chain and vendor
compromises, RMM compromises, cloud and authentication provider incidents,
malicious browser extensions, end-of-life notices, withdrawn or defective
updates, configuration recommendations, industry and regional threats and
service outages.

A non-CVE threat is a `Threat` with a `TI-<uuid>` canonical key (119.9). It
reaches the store in one of two ways:

* **TAXII / STIX** (feeds/taxii.py): each campaign, intrusion set, malware
  family, threat actor, report or named indicator is an advisory record
  without a CVE, written by `intel.store.ingest` (one advisory store; the
  119.9 alias dedup and revision history apply). Its payload carries
  `threat_kind`, `threat_name`, `industries`, `regions` and `tags`, which the
  store ignores; `apply_records` then sets them on the record's TI threat and
  merges TI threats that carry the same normalised name
  (`merge.merge_threat`, nothing deleted).
* **News clusters** (feeds/rss.py): a cluster of stories with no CVE that at
  least `MIN_CORROBORATING_SOURCES` different sources report, and that
  `classify` puts in a non-CVE category, becomes one TI threat
  (`threat_for_news_cluster`). A single outlet never creates a threat.

Classification is deterministic (keyword rules below, word boundaries,
first matching rule sets the kind); no AI is involved. A non-CVE threat has
no severity unless a source states one (unknown is not low), and never
affects a customer by itself: correlation of non-CVE threats with customer
evidence is 119.10.

    classify(*texts) -> Classification(kind, tags, industries, regions)
    name_alias(name) -> 'name:<normalised>'
    apply_records(source, records, now=None) -> int (threats updated)
    threat_for_news_cluster(cluster_key, headline, summary, classification, now=None) -> Threat
"""
from __future__ import annotations

import re
import uuid
from dataclasses import dataclass, field

from django.db import transaction
from django.utils import timezone

MIN_CORROBORATING_SOURCES = 2
MAX_ALIASES = 100

# (kind, tag, pattern). Order matters: the first rule that matches sets the kind; every match adds its tag.
_RULES = (
    ('rmm_compromise', 'rmm_compromise',
     r'\b(rmm|remote monitoring and management|remote (access|management) (tool|software|platform)s?|'
     r'screenconnect|connectwise control|anydesk|teamviewer|splashtop|kaseya|simplehelp|atera|n-able|'
     r'ninjaone|datto rmm)\b.{0,80}\b(compromis\w*|breach\w*|abus\w*|hijack\w*|exploit\w*|attack\w*)'),
    ('browser_extension', 'browser_extension',
     r'\b(malicious|rogue|hijacked|compromised|fake)\b.{0,40}\b(browser|chrome|edge|firefox|safari)? ?'
     r'(extensions?|add-ons?)\b'),
    ('auth_provider_incident', 'auth_provider_incident',
     r'\b(okta|entra id|azure ad|auth0|duo|ping identity|onelogin|identity provider|sso provider)\b.{0,60}'
     r'\b(breach\w*|incident|compromis\w*|outage)'),
    ('bec', 'bec', r'\b(business email compromise|bec (scam|attack|campaign)s?|invoice fraud|ceo fraud|'
                   r'payment diversion)\b'),
    ('identity', 'mfa_fatigue', r'\b(mfa (fatigue|bombing|spam)|push (bombing|fatigue)|mfa prompt bombing)\b'),
    ('identity', 'identity_attack',
     r'\b(credential stuffing|password spray\w*|account takeover|session (hijack\w*|token theft)|'
     r'token theft|adversary-in-the-middle|aitm|consent phishing|oauth (abuse|phishing))\b'),
    ('supply_chain', 'supply_chain',
     r'\b(supply[- ]chain|malicious (npm|pypi|package|packages|library|update)|trojani[sz]ed|'
     r'typosquat\w*|compromised (build|update server|package))\b'),
    ('vendor_compromise', 'vendor_compromise',
     r'\b(vendor|provider|supplier|msp)\b.{0,40}\b(was |were |has been |have been )?(compromised|hacked)\b'),
    ('cloud_incident', 'cloud_incident',
     r'\b(aws|amazon web services|azure|google cloud|gcp|microsoft 365|office 365|m365|salesforce|snowflake)\b'
     r'.{0,60}\b(breach\w*|incident|compromis\w*|data theft|exposed)'),
    ('vendor_breach', 'data_breach', r'\b(data breach|breach (disclosed|notification)|customer data (stolen|exposed)|'
                                     r'data (leak|theft))\b'),
    ('update_withdrawn', 'update_withdrawn',
     r'\b(update|patch|hotfix|firmware)s?\b.{0,40}\b(pulled|withdrawn|recalled|retracted)\b|'
     r'\b(pulls|withdraws|recalls|retracts)\b.{0,40}\b(update|patch|hotfix|firmware)'),
    ('update_defective', 'update_defective',
     r'\b(update|patch|hotfix|firmware)s?\b.{0,50}\b(breaks|broke|causes|caused|triggers)\b.{0,40}'
     r'\b(crash\w*|boot ?loops?|bsod|blue screens?|outages?|failures?|issues)\b|\b(defective|faulty|buggy) '
     r'(update|patch)'),
    ('eol', 'end_of_life', r'\b(end[- ]of[- ](life|support)|eol|reaches end|no longer (supported|receive))\b'),
    ('config_recommendation', 'config_guidance',
     r'\b(hardening guid\w*|configuration guid\w*|security baseline|recommends? (disabling|enabling)|'
     r'urges? (admins|administrators|customers) to (disable|enable|configure))\b'),
    ('outage', 'outage', r'\b(outage|service disruption|services? (down|degraded)|global outage)\b'),
    ('phishing', 'phishing', r'\b(phishing|smishing|vishing|quishing|lure|credential harvest\w*)\b'),
    ('campaign', 'ransomware', r'\b(ransomware|ransom gang|extortion gang|double extortion|encryptor)\b'),
    ('campaign', 'campaign', r'\b(campaign|threat actor|apt\d*|botnet|infostealer|stealer|backdoor|malware|'
                             r'wiper|loader|intrusion set)\b'),
)
_COMPILED = tuple((k, t, re.compile(p, re.I | re.S)) for k, t, p in _RULES)

INDUSTRIES = (
    ('healthcare', r'\b(healthcare|health care|hospitals?|medical|clinics?|pharma\w*)\b'),
    ('finance', r'\b(banks?|banking|financial (services|institutions?|sector)|credit unions?|fintech|insurance)\b'),
    ('education', r'\b(education|schools?|universit(y|ies)|colleges?|k-12)\b'),
    ('government', r'\b(government|municipal\w*|federal agenc\w*|public sector|state agenc\w*)\b'),
    ('manufacturing', r'\b(manufactur\w*|industrial|ics|ot networks?|factor(y|ies))\b'),
    ('retail', r'\b(retail\w*|e-?commerce|hospitality|restaurants?)\b'),
    ('energy', r'\b(energy|utilit(y|ies)|oil and gas|power grid|electric)\b'),
    ('legal', r'\b(law firms?|legal sector|attorneys?)\b'),
    ('nonprofit', r'\b(non-?profits?|charit(y|ies)|ngos?)\b'),
    ('technology', r'\b(managed service providers?|msps?|saas providers?|software vendors?)\b'),
)
_INDUSTRY_RE = tuple((k, re.compile(p, re.I)) for k, p in INDUSTRIES)
REGIONS = (
    ('north_america', r'\b(United States|U\.S\.|USA|Canada|Mexico|North America)\b|\bUS\b'),
    ('europe', r'\b(Europe\w*|Germany|German|France|French|Italy|Spain|Netherlands|Poland|Ukraine|Nordic)\b|'
               r'\b(EU|UK)\b|\bUnited Kingdom\b'),
    ('asia_pacific', r'\b(Asia|APAC|Japan|India|Australia|Singapore|South Korea|Taiwan|China|Philippines)\b'),
    ('latin_america', r'\b(Latin America|LATAM|Brazil|Argentina|Chile|Colombia)\b'),
    ('middle_east_africa', r'\b(Middle East|Israel|Saudi|UAE|Iran|Africa|Nigeria|Kenya|South Africa)\b'),
)
_REGION_RE = tuple((k, re.compile(p)) for k, p in REGIONS)


@dataclass
class Classification:
    kind: str = ''                     # '' = no non-CVE category recognised
    tags: list = field(default_factory=list)
    industries: list = field(default_factory=list)
    regions: list = field(default_factory=list)


def classify(*texts) -> Classification:
    """Deterministic category of free text (headline, summary, labels)."""
    text = ' '.join(t for t in texts if isinstance(t, str))[:20000]
    out = Classification()
    if not text.strip():
        return out
    for kind, tag, rx in _COMPILED:
        if rx.search(text):
            if not out.kind:
                out.kind = kind
            if tag not in out.tags:
                out.tags.append(tag)
    out.industries = [k for k, rx in _INDUSTRY_RE if rx.search(text)]
    out.regions = [k for k, rx in _REGION_RE if rx.search(text)]
    return out


def normalise_name(name) -> str:
    s = re.sub(r'[^a-z0-9]+', '-', str(name or '').lower()).strip('-')
    return s[:120]


def name_alias(name) -> str:
    n = normalise_name(name)
    return f'name:{n}' if len(n) >= 3 else ''


def _union(existing, extra, limit=50):
    out = list(existing or [])
    for v in extra or ():
        if v and v not in out:
            out.append(v)
    return out[:limit]


def _ti_name_index(exclude_pk=None):
    """{name alias: oldest threat pk} over live non-CVE threats (one query)."""
    from ..models import Threat
    index = {}
    rows = (Threat.objects.filter(canonical_key__startswith='TI-', merged_into__isnull=True)
            .exclude(kind='vulnerability').order_by('pk').values_list('pk', 'kind', 'aliases'))
    for pk, kind, aliases in rows:
        if pk == exclude_pk:
            continue
        for a in aliases or ():
            if isinstance(a, str) and a.startswith('name:'):
                index.setdefault(a, pk)
    return index


def apply_records(source, records, now=None) -> int:
    """Set the non-CVE facts of TAXII / custom records (payload keys
    threat_kind, threat_name, industries, regions, tags) on the TI threats
    the advisory store grouped them under, then merge TI threats with the same
    normalised name into the oldest one. CVE threats are never touched here.
    Returns the number of threats updated."""
    from ..models import Advisory, Threat
    from .merge import merge_threat
    now = now or timezone.now()
    facts = {}
    for rec in records:
        p = getattr(rec, 'payload', None) or {}
        if getattr(rec, 'kind', '') != 'advisory' or not p.get('threat_kind'):
            continue
        facts[str(rec.source_record_id)[:200]] = p
    if not facts:
        return 0
    advs = (Advisory.objects.filter(intel_source=source, source_advisory_id__in=list(facts))
            .select_related('threat'))
    updated = 0
    with transaction.atomic():
        index = _ti_name_index()
        for adv in advs:
            threat = adv.threat
            if threat is None or not threat.canonical_key.startswith('TI-') or threat.merged_into_id:
                continue
            p = facts[adv.source_advisory_id]
            kind = str(p.get('threat_kind') or '')
            valid = {k for k, _l in Threat._meta.get_field('kind').choices}
            if kind not in valid or kind == 'vulnerability':
                continue
            alias = name_alias(p.get('threat_name') or adv.title)
            changed = []
            if threat.kind == 'vulnerability':
                threat.kind = kind
                changed.append('kind')
            for fname, extra in (('industries', p.get('industries')), ('regions', p.get('regions'))):
                merged = _union(getattr(threat, fname), [str(v)[:60] for v in (extra or ()) if v])
                if merged != list(getattr(threat, fname) or []):
                    setattr(threat, fname, merged)
                    changed.append(fname)
            aliases = _union(threat.aliases, [alias] if alias else [], MAX_ALIASES)
            if aliases != list(threat.aliases or []):
                threat.aliases = aliases
                changed.append('aliases')
            if not threat.title:
                threat.title = adv.title[:300]
                changed.append('title')
            if changed:
                threat.save(update_fields=changed + ['updated_at'])
                updated += 1
            twin = index.get(alias) if alias else None
            if twin and twin != threat.pk:
                older, newer = sorted([twin, threat.pk])
                merge_threat(Threat.objects.get(pk=newer), Threat.objects.get(pk=older), now)
                index[alias] = older
            elif alias:
                index.setdefault(alias, threat.pk)
    return updated


def _collect_facts(records):
    facts = {}
    for rec in records:
        if getattr(rec, 'kind', '') == 'threat_facts':
            f = facts.setdefault(str(rec.source_record_id)[:200], {'industries': [], 'regions': []})
            for k in ('industries', 'regions'):
                f[k] = _union(f[k], [str(v)[:60] for v in (rec.payload or {}).get(k) or () if v], 20)
    return facts


def _apply_facts_to(threat, fact):
    """Union `fact` into a TI threat; True when it changed and was saved."""
    if threat is None or not threat.canonical_key.startswith('TI-') or threat.merged_into_id:
        return False
    changed = []
    for fname in ('industries', 'regions'):
        merged = _union(getattr(threat, fname), fact[fname])
        if merged != list(getattr(threat, fname) or []):
            setattr(threat, fname, merged)
            changed.append(fname)
    if changed:
        threat.save(update_fields=changed + ['updated_at'])
    return bool(changed)


def apply_threat_facts(source, records) -> int:
    """`threat_facts` records (119.8, STIX relationships that arrive after
    their threat was stored): add industries and regions to the TI threat of
    the source's advisory with that STIX id. Union only; CVE threats and
    other sources' advisories are never touched. Returns threats updated."""
    from ..models import Advisory
    facts = _collect_facts(records)
    if not facts:
        return 0
    updated = 0
    with transaction.atomic():
        advs = (Advisory.objects.filter(intel_source=source, source_advisory_id__in=list(facts))
                .select_related('threat'))
        for adv in advs:
            if _apply_facts_to(adv.threat, facts[adv.source_advisory_id]):
                updated += 1
    return updated


def threat_facts_sink(source, records, run=None):
    """The `threat_facts` sink: (new, updated, failed) for the run counts."""
    records = list(records)
    return 0, apply_threat_facts(source, records), 0


def threat_for_news_cluster(cluster_key, headline, summary, classification, now=None):
    """The TI threat of a corroborated news cluster (created once; the
    cluster key is kept as an alias so a replay finds it). The caller checks
    corroboration; this only creates or returns the threat."""
    from ..models import Threat
    now = now or timezone.now()
    alias = f'news-cluster:{cluster_key}'[:120]
    for pk, aliases in (Threat.objects.filter(canonical_key__startswith='TI-', merged_into__isnull=True)
                        .exclude(kind='vulnerability').values_list('pk', 'aliases')):
        if alias in (aliases or ()):
            return Threat.objects.get(pk=pk)
    name = name_alias(headline)
    return Threat.objects.create(
        canonical_key=f'TI-{uuid.uuid4()}', kind=classification.kind, title=str(headline or '')[:300],
        summary=str(summary or '')[:4000], industries=list(classification.industries)[:50],
        regions=list(classification.regions)[:50], aliases=[a for a in (alias, name) if a],
        last_material_change_at=now,
        provenance={'title': {'source': 'news', 'advisory': None, 'value': str(headline or '')[:300]},
                    'sources': ['news']})
