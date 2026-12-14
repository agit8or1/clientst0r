"""Built-in intelligence source definitions (119.4), from the source matrix
(docs/threat_intel/SOURCES.md, checked 2026-12-12).

Every built-in source is created DISABLED: enabling one is the
administrator's consent to that outbound traffic (PROGRAM section 7). The
fetcher that reads each one is added by its owning id (119.6 core feeds,
119.7 ecosystem and vendor feeds, 119.8 news); until then the source is
listed with "no fetcher yet" and never runs.

SANS Internet Storm Center is deliberately NOT built in (owner decision 3:
non-commercial terms and contact details required in the User-Agent); an
administrator may add it as a custom feed under their own terms.

Rows are created on demand (the Intelligence sources page lists every
definition; "Add built-in definitions" or enabling one creates its row,
disabled until then), never by a migration, so an install has no source row
before an administrator looks at them.
"""
from __future__ import annotations

NVD_NOTICE = 'This product uses data from the NVD API but is not endorsed or certified by the NVD.'


def _src(key, label, kind, url, *, owner, supplies, trust='high', priority=100, interval=360, rate=None,
         auth='none', terms='', licence='', attribution='', category='', recommended=False, note=''):
    return {'key': key, 'label': label, 'kind': kind, 'url': url, 'owner': owner, 'supplies': tuple(supplies),
            'trust_level': trust, 'priority': priority, 'poll_interval_minutes': interval,
            'rate_limit_per_minute': rate, 'auth_mode': auth, 'terms_url': terms, 'licence': licence,
            'attribution': attribution, 'category': category, 'recommended': recommended, 'note': note}


BUILTIN_SOURCES = (
    # --- core vulnerability sources (119.6) ---------------------------------------------------------
    _src('cisa_kev', 'CISA Known Exploited Vulnerabilities', 'exploitation',
         'https://www.cisa.gov/sites/default/files/feeds/known_exploited_vulnerabilities.json',
         owner='119.6', supplies=('threat_signal',), trust='authoritative', priority=10, interval=360, rate=6,
         terms='https://www.cisa.gov/sites/default/files/licenses/kev/license.txt', licence='CC0 1.0',
         attribution='CISA Known Exploited Vulnerabilities Catalog (no endorsement implied).',
         category='Core vulnerability', recommended=True),
    _src('nvd', 'NIST National Vulnerability Database (CVE API 2.0)', 'vuln_catalog',
         'https://services.nvd.nist.gov/rest/json/cves/2.0', owner='119.6', supplies=('advisory',),
         trust='authoritative', priority=20, interval=120, rate=None, auth='api_key',
         terms='https://nvd.nist.gov/developers/terms-of-use', licence='NVD terms of use',
         attribution=NVD_NOTICE, category='Core vulnerability', recommended=True,
         note='Optional free API key (sent in the apiKey header, checked 2026-12-13) raises the limit from 5 to 50 '
              'requests per 30 seconds; the fetcher paces itself to the limit that applies (leave the rate limit '
              'empty; a value only lowers it).'),
    _src('epss', 'FIRST Exploit Prediction Scoring System (EPSS)', 'scoring',
         'https://epss.empiricalsecurity.com/epss_scores-current.csv.gz', owner='119.6',
         supplies=('threat_signal',), trust='authoritative', priority=30, interval=1440, rate=6,
         terms='https://www.first.org/epss/faq', licence='Published freely; attribution requested',
         attribution='EPSS scores by FIRST (https://www.first.org/epss).', category='Core vulnerability',
         recommended=True, note='Daily gzip CSV (bulk); the API is for small lookups only.'),
    _src('vulnrichment', 'CISA Vulnrichment', 'vuln_catalog', 'https://github.com/cisagov/vulnrichment',
         owner='119.6', supplies=('threat_signal',), trust='authoritative', priority=35, interval=1440, rate=60,
         licence='CC0-1.0', attribution='CISA Vulnrichment (SSVC decision points).', category='Core vulnerability',
         recommended=True, note='Read from the CISA ADP container of the CVE List records (one file per changed '
                                'CVE from raw.githubusercontent.com; the delta log covers 30 days).'),
    _src('cvelist', 'CVE List (CVE JSON 5)', 'vuln_catalog', 'https://github.com/CVEProject/cvelistV5',
         owner='119.6', supplies=('advisory',), trust='authoritative', priority=25, interval=60, rate=60,
         terms='https://www.cve.org/Legal/TermsOfUse', licence='CVE Program Terms of Use',
         attribution='CVE records Copyright The MITRE Corporation; used under the CVE Program Terms of Use.',
         category='Core vulnerability', note='Optional: NVD already republishes CVE records. One file per changed '
                                             'CVE from raw.githubusercontent.com; the delta log covers 30 days.'),
    # --- ecosystem, vendor and CERT advisories (119.7) ----------------------------------------------
    _src('osv', 'OSV.dev (bulk export)', 'ecosystem', 'https://storage.googleapis.com/osv-vulnerabilities/all.zip',
         owner='119.7', supplies=('advisory',), trust='high', priority=40, interval=1440, rate=6,
         terms='https://google.github.io/osv.dev/data/', licence='Per source record (stored with each record)',
         attribution='Open Source Vulnerabilities (OSV.dev).', category='Ecosystem', recommended=True,
         note='Bulk download only: no customer package list is ever sent. Chainguard / Wolfi records '
              '(CC-BY-NC-ND) are excluded by default.'),
    _src('ghsa', 'GitHub Advisory Database', 'ecosystem', 'https://api.github.com/advisories', owner='119.7',
         supplies=('advisory',), trust='high', priority=45, interval=360, rate=1, auth='bearer',
         terms='https://github.com/github/advisory-database', licence='CC-BY 4.0',
         attribution='GitHub Advisory Database (CC-BY 4.0).', category='Ecosystem',
         note='60 requests per hour without a token; the OSV export already contains these advisories.'),
    _src('msrc', 'Microsoft Security Response Center (CSAF)', 'vendor',
         'https://msrc.microsoft.com/csaf/provider-metadata.json', owner='119.7',
         supplies=('advisory', 'supersedence'), trust='authoritative', priority=50, interval=360, rate=10,
         attribution='Microsoft Security Response Center.', category='Vendor', recommended=True,
         note='API terms not verified.'),
    _src('csaf_redhat', 'Red Hat CSAF / VEX', 'vendor',
         'https://security.access.redhat.com/data/csaf/v2/provider-metadata.json', owner='119.7',
         supplies=('advisory',), trust='authoritative', priority=55, interval=360, rate=10, licence='CC-BY 4.0',
         attribution='Red Hat Product Security CSAF data.', category='Vendor'),
    _src('csaf_siemens', 'Siemens ProductCERT CSAF', 'vendor',
         'https://cert-portal.siemens.com/productcert/csaf/provider-metadata.json', owner='119.7',
         supplies=('advisory',), trust='authoritative', priority=55, interval=720, rate=10,
         attribution='Siemens ProductCERT.', category='Vendor', note='Terms not verified.'),
    _src('cert_eu', 'CERT-EU security advisories', 'cert', 'https://cert.europa.eu/publications/security-advisories-rss',
         owner='119.7', supplies=('advisory',), trust='high', priority=60, interval=120, rate=6,
         terms='https://cert.europa.eu/legal-notice', licence='CC BY 4.0', attribution='CERT-EU.', category='CERT'),
    _src('certcc', 'CERT/CC Vulnerability Notes', 'cert', 'https://www.kb.cert.org/vuls/api/', owner='119.7',
         supplies=('advisory',), trust='high', priority=60, interval=720, rate=6,
         attribution='CERT Coordination Center.', category='CERT', note='Terms not verified.'),
    _src('cisa_advisories', 'CISA cybersecurity advisories (RSS)', 'cert',
         'https://www.cisa.gov/cybersecurity-advisories/all.xml', owner='119.7', supplies=('advisory',),
         trust='authoritative', priority=60, interval=120, rate=6, attribution='CISA.', category='CERT',
         note='Automated clients may get HTTP 403; a failed fetch is recorded, never retried hard.'),
    _src('fortiguard_psirt', 'FortiGuard PSIRT advisories (RSS)', 'vendor',
         'https://filestore.fortinet.com/fortiguard/rss/ir.xml', owner='119.7', supplies=('advisory',),
         trust='high', priority=65, interval=360, rate=6, attribution='FortiGuard Labs PSIRT.', category='Vendor',
         note='Metadata and CVE ids only; affected versions come from NVD / CSAF.'),
    _src('endoflife_date', 'endoflife.date product lifecycle', 'lifecycle', 'https://endoflife.date/api/v1/products',
         owner='119.7', supplies=('lifecycle',), trust='medium', priority=80, interval=1440, rate=6,
         terms='https://github.com/endoflife-date/endoflife.date', licence='MIT',
         attribution='Lifecycle data from endoflife.date (MIT).', category='Lifecycle', recommended=True,
         note='Beta API pinned to v1; a schema change fails the run visibly.'),
    # --- security news, metadata only (119.8) -------------------------------------------------------
    _src('news_bleepingcomputer', 'BleepingComputer', 'news', 'https://www.bleepingcomputer.com/feed/',
         owner='119.8', supplies=('news',), trust='low', priority=200, interval=30, rate=2, category='News'),
    _src('news_thehackernews', 'The Hacker News', 'news', 'https://feeds.feedburner.com/TheHackersNews',
         owner='119.8', supplies=('news',), trust='low', priority=200, interval=30, rate=2, category='News'),
    _src('news_securityweek', 'SecurityWeek', 'news', 'https://www.securityweek.com/feed/', owner='119.8',
         supplies=('news',), trust='low', priority=200, interval=30, rate=2, category='News'),
    _src('news_krebs', 'KrebsOnSecurity', 'news', 'https://krebsonsecurity.com/feed/', owner='119.8',
         supplies=('news',), trust='low', priority=200, interval=60, rate=2, category='News'),
    _src('news_microsoft_security', 'Microsoft Security blog', 'news',
         'https://www.microsoft.com/en-us/security/blog/feed/', owner='119.8', supplies=('news',), trust='medium',
         priority=190, interval=60, rate=2, category='News'),
    _src('news_microsoft_ti', 'Microsoft Threat Intelligence', 'news',
         'https://www.microsoft.com/en-us/security/blog/topic/threat-intelligence/feed/', owner='119.8',
         supplies=('news',), trust='medium', priority=190, interval=60, rate=2, category='News'),
    _src('news_google_ti', 'Google Threat Intelligence', 'news',
         'https://feeds.feedburner.com/threatintelligence/pvexyqv7v0v', owner='119.8', supplies=('news',),
         trust='medium', priority=190, interval=60, rate=2, category='News'),
    _src('news_talos', 'Cisco Talos', 'news', 'https://blog.talosintelligence.com/rss/', owner='119.8',
         supplies=('news',), trust='medium', priority=190, interval=60, rate=2, category='News',
         note='Automated clients may get HTTP 403.'),
    _src('news_unit42', 'Palo Alto Networks Unit 42', 'news', 'https://unit42.paloaltonetworks.com/feed/',
         owner='119.8', supplies=('news',), trust='medium', priority=190, interval=60, rate=2, category='News'),
    _src('news_fortiguard_research', 'FortiGuard Labs threat research', 'news',
         'https://feeds.fortinet.com/fortinet/blog/threat-research', owner='119.8', supplies=('news',),
         trust='medium', priority=190, interval=60, rate=2, category='News'),
    _src('news_fortiguard_outbreak', 'FortiGuard Outbreak Alerts', 'news',
         'https://filestore.fortinet.com/fortiguard/rss/outbreakalert.xml', owner='119.8', supplies=('news',),
         trust='medium', priority=190, interval=60, rate=2, category='News'),
    _src('news_sophos', 'Sophos X-Ops', 'news', 'https://www.sophos.com/en-us/blog/feed', owner='119.8',
         supplies=('news',), trust='medium', priority=190, interval=60, rate=2, category='News'),
    _src('news_sentinellabs', 'SentinelLabs', 'news', 'https://www.sentinelone.com/labs/feed/', owner='119.8',
         supplies=('news',), trust='medium', priority=190, interval=60, rate=2, category='News'),
    _src('news_crowdstrike', 'CrowdStrike blog', 'news', 'https://www.crowdstrike.com/en-us/blog/feed',
         owner='119.8', supplies=('news',), trust='medium', priority=190, interval=60, rate=2, category='News'),
)
BUILTIN_BY_KEY = {s['key']: s for s in BUILTIN_SOURCES}
MODEL_FIELDS = ('label', 'kind', 'url', 'auth_mode', 'trust_level', 'priority', 'poll_interval_minutes',
                'rate_limit_per_minute', 'terms_url', 'licence', 'attribution', 'category', 'note')
# Descriptive fields refreshed on existing built-in rows; operational ones (enabled, credential,
# interval, rate limit, URL, checkpoint, and since 119.6 category, trust level and priority) are the
# administrator's and never overwritten.
REFRESHED_FIELDS = ('label', 'kind', 'terms_url', 'licence', 'attribution')   # 119.6: category is editable


def sync_builtin_sources(model=None) -> dict:
    """Create every missing built-in source (disabled) and refresh the
    descriptive fields of existing ones. Idempotent; never enables, deletes
    or touches credentials. `model` is IntelSource (or a migration's copy)."""
    if model is None:
        from ..models import IntelSource as model
    created = refreshed = 0
    existing = {s.key: s for s in model.objects.filter(key__in=list(BUILTIN_BY_KEY))}
    for spec in BUILTIN_SOURCES:
        row = existing.get(spec['key'])
        if row is None:
            model.objects.create(key=spec['key'], enabled=False, is_builtin=True,
                                 **{f: spec[f] for f in MODEL_FIELDS})
            created += 1
            continue
        if not row.is_builtin:
            continue   # an administrator's own source with the same key is left alone
        changed = [f for f in REFRESHED_FIELDS if getattr(row, f) != spec[f]]
        if changed:
            for f in changed:
                setattr(row, f, spec[f])
            row.save(update_fields=changed)
            refreshed += 1
    return {'created': created, 'refreshed': refreshed}


def ensure_source(key, model=None):
    """The IntelSource row of one built-in definition (created disabled when
    missing). Returns None for an unknown key."""
    spec = BUILTIN_BY_KEY.get(key)
    if spec is None:
        return None
    if model is None:
        from ..models import IntelSource as model
    row = model.objects.filter(key=key).first()
    if row is None:
        row = model.objects.create(key=key, enabled=False, is_builtin=True, **{f: spec[f] for f in MODEL_FIELDS})
    return row
