"""OSV.dev bulk ecosystem exports (119.7).

Bulk data only: no customer package list is ever sent (the `/query` API is
never used). Layout (https://google.github.io/osv.dev/data/): under the
source URL's directory (`.../osv-vulnerabilities/`) each ecosystem has
`<ECOSYSTEM>/all.zip` (one OSV JSON per member) and
`<ECOSYSTEM>/modified_id.csv` ("<modified ISO time>,<id>", newest first).

Per run and per configured ecosystem (`checkpoint['ecosystems']`, default
`DEFAULT_ECOSYSTEMS`):

* first time (no `since` for the ecosystem): download `all.zip` through the
  119.4 `download_to_file` caps (bytes received, decompressed total, per
  member ratio, member count; members land in numbered files, so archive
  paths never reach the filesystem), parse each member, and remember the
  newest `modified` seen. At most one ecosystem bootstraps per run;
* afterwards: read `modified_id.csv`, take the ids modified after `since`
  (oldest first, at most `MAX_CHANGED_PER_RUN`) and fetch each
  `<ECOSYSTEM>/<id>.json`; `since` moves to the newest record read.

Licences are per source record. Chainguard and Wolfi records (CC-BY-NC-ND)
are excluded (ecosystems and the CGA- prefix), as are malicious-package
reports (MAL-) unless `checkpoint['include_malicious']` is set. Withdrawn
records are stored as withdrawn. OSV gives CVSS as a vector only, so no
score is stored from it (NVD supplies scores); `database_specific.severity`
gives the severity band where present.
"""
from __future__ import annotations

import csv
import io
import re
from urllib.parse import quote

from core import safe_http

from ..sources.connector import FeedConnector
from . import advisory_parse as P
from .base import FeedRecord, FetchResult
from .csaf import utc_key

DEFAULT_ECOSYSTEMS = ('PyPI', 'npm', 'Maven', 'NuGet', 'Go', 'crates.io', 'RubyGems', 'Packagist')
EXCLUDED_ECOSYSTEMS = ('chainguard', 'wolfi')
EXCLUDED_PREFIXES = ('CGA-',)
MALICIOUS_PREFIX = 'MAL-'
MAX_CHANGED_PER_RUN = 500
ZIP_MAX_BYTES = 400 * 1024 * 1024
ZIP_MAX_DECOMPRESSED = 2 * 1024 * 1024 * 1024
ZIP_MAX_MEMBERS = 300000
RECORD_MAX_BYTES = 4 * 1024 * 1024
_ECO_RE = re.compile(r'^[A-Za-z0-9 .:_-]{1,60}$')
_ID_RE = re.compile(r'^[A-Za-z0-9][A-Za-z0-9._:-]{1,120}$')
SEVERITY = {'critical': 'critical', 'high': 'high', 'moderate': 'medium', 'medium': 'medium', 'low': 'low'}
PURL_TYPES = {'pypi': 'pypi', 'npm': 'npm', 'maven': 'maven', 'nuget': 'nuget', 'go': 'golang',
              'crates.io': 'cargo', 'rubygems': 'gem', 'packagist': 'composer', 'hex': 'hex', 'pub': 'pub'}


def _purl(ecosystem, name):
    ptype = PURL_TYPES.get(ecosystem.lower())
    if not ptype or not name:
        return ''
    if ptype == 'maven' and ':' in name:
        group, art = name.split(':', 1)
        return f'pkg:maven/{quote(group)}/{quote(art)}'
    return f'pkg:{ptype}/{quote(name, safe="/@")}'


def excluded(osv_id, ecosystem='', include_malicious=False):
    eco = (ecosystem or '').split(':', 1)[0].strip().lower()
    if eco in EXCLUDED_ECOSYSTEMS or osv_id.startswith(EXCLUDED_PREFIXES):
        return True
    return osv_id.startswith(MALICIOUS_PREFIX) and not include_malicious


def parse_record(data, *, include_malicious=False, base_url=''):
    """One OSV JSON record -> advisory FeedRecord, None when excluded, or
    ParseError."""
    data = P.as_dict(data)
    osv_id = P.text(data.get('id'), 120)
    if not osv_id or not _ID_RE.match(osv_id):
        raise P.ParseError('OSV record without a valid id')
    affected_raw = P.as_list(data.get('affected'), 1000)
    ecosystems = [P.text(P.dget(a, 'package', 'ecosystem'), 60) for a in affected_raw]
    if excluded(osv_id, ecosystems[0] if ecosystems else '', include_malicious) or \
            any(excluded(osv_id, e, include_malicious) for e in ecosystems):
        return None
    ids = [osv_id] + [P.text(a, 120) for a in P.as_list(data.get('aliases'), 100)] + \
        [P.text(a, 120) for a in P.as_list(data.get('upstream'), 100)]
    cves = [i.upper() for i in ids if P.CVE_RE.fullmatch(i)]
    aliases = [i for i in dict.fromkeys(ids) if i and i.upper() not in cves][:100]
    affected = []
    for a in affected_raw:
        a = P.as_dict(a)
        pkg = P.as_dict(a.get('package'))
        eco, name = P.text(pkg.get('ecosystem'), 60), P.text(pkg.get('name'), 300)
        if not name:
            continue
        purl = P.text(pkg.get('purl'), 500) or _purl(eco, name)
        ranges = []
        for r in P.as_list(a.get('ranges'), 50):
            r = P.as_dict(r)
            rtype = P.text(r.get('type'), 20).upper()
            if rtype == 'GIT':
                continue   # commit hashes never compare with installed versions
            scheme = 'semver' if rtype == 'SEMVER' else P.scheme_for(ecosystem=eco, purl=purl)
            ranges.extend(P.osv_event_ranges(r.get('events'), scheme))
        versions = [P.text(v, 80) for v in P.as_list(a.get('versions'), 2000) if P.text(v, 80)]
        if not ranges and versions:
            scheme = P.scheme_for(ecosystem=eco, purl=purl)
            ranges = [{'scheme': scheme, 'introduced': v, 'last_affected': v} for v in versions[:50]]
        fixed = [rg['fixed'] for rg in ranges if rg.get('fixed')]
        affected.append({'vendor': eco, 'product': name, 'purl': purl.split('@', 1)[0],
                         'version_ranges': ranges[:50], 'fixed_versions': list(dict.fromkeys(fixed))[:50],
                         'platform': eco.split(':', 1)[1][:120] if ':' in eco else ''})
    sev = P.text(P.dget(data, 'database_specific', 'severity'), 20).lower()
    payload = {
        'cve_ids': cves, 'aliases': aliases,
        'title': P.clean_text(data.get('summary'), 300) or osv_id,
        'description': P.clean_text(data.get('details'), 10000),
        'severity': SEVERITY.get(sev, ''),
        'status': 'withdrawn' if data.get('withdrawn') else 'published',
        'published_at': P.iso(data.get('published')),
        'modified_at': P.iso(data.get('modified')),
        'references': P.http_urls(P.as_dict(r).get('url') for r in P.as_list(data.get('references'), 200)),
        'affected': affected[:500],
    }
    if any(fv for a in affected for fv in a['fixed_versions']):
        payload['patch_available'] = True
    eco0 = affected[0]['vendor'] if affected else ''
    raw = f'{base_url}{quote(eco0)}/{quote(osv_id)}.json' if base_url and eco0 else ''
    return FeedRecord('advisory', osv_id, payload, raw_ref=raw)


class OsvConnector(FeedConnector):
    key = 'osv'
    label = 'OSV.dev bulk export'
    kinds = ('ecosystem', 'custom')
    supplies = ('advisory',)
    default_interval_minutes = 1440

    def base_url(self, source):
        url = source.url
        return url.rsplit('/', 1)[0] + '/' if url.endswith('.zip') or not url.endswith('/') else url

    def test_url(self, source):
        return self.base_url(source) + 'ecosystems.txt'

    def rate_wait(self, source):
        rate = getattr(source, 'rate_limit_per_minute', None) or 30
        return min(60.0 / rate * 1.5, 30.0)

    def ecosystems(self, checkpoint):
        raw = checkpoint.get('ecosystems') or DEFAULT_ECOSYSTEMS
        out = []
        for e in raw if isinstance(raw, (list, tuple)) else []:
            e = P.text(e, 60)
            if e and _ECO_RE.match(e) and e.lower() not in EXCLUDED_ECOSYSTEMS and e not in out:
                out.append(e)
        return out[:40]

    def _bootstrap(self, source, eco, include_mal, result):
        url = f'{self.base_url(source)}{quote(eco)}/all.zip'
        newest = ''
        with self.download(source, url, decompress='zip', conditional=False, max_bytes=ZIP_MAX_BYTES,
                           max_decompressed_bytes=ZIP_MAX_DECOMPRESSED, max_zip_members=ZIP_MAX_MEMBERS,
                           timeout=900, rate_wait=self.rate_wait(source)) as res:
            result.http_status = res.status_code
            for name, path in res.members:
                if not name.endswith('.json'):
                    continue
                try:
                    data = P.load_json_file(path, max_bytes=RECORD_MAX_BYTES)
                    rec = parse_record(data, include_malicious=include_mal, base_url=self.base_url(source))
                except P.ParseError as exc:
                    result.failed += 1
                    if len(result.errors) < 20:
                        result.errors.append(f'{eco}/{name[:80]}: {exc}')
                    continue
                if rec is None:
                    continue
                result.records.append(rec)
                newest = max(newest, utc_key(rec.payload.get('modified_at')))
        return newest

    def _changed(self, source, eco, since):
        body, res = self.get_bytes(source, f'{self.base_url(source)}{quote(eco)}/modified_id.csv',
                                   max_bytes=64 * 1024 * 1024, conditional=False, rate_wait=self.rate_wait(source))
        rows = []
        for n, row in enumerate(csv.reader(io.StringIO((body or b'').decode('utf-8', 'replace')))):
            if n > 1000000 or len(row) < 2:
                continue
            ts, osv_id = utc_key(row[0]), row[1].strip()
            if '/' in osv_id:   # top-level file form "<ecosystem>/<id>"
                osv_id = osv_id.rsplit('/', 1)[1]
            if not ts or not _ID_RE.match(osv_id):
                continue
            if ts <= since:
                break   # newest first: everything after this is older
            rows.append((ts, osv_id))
        rows.reverse()
        return rows, res

    def fetch(self, source, checkpoint):
        cp = dict(checkpoint or {})
        result = FetchResult(checkpoint=cp)
        include_mal = bool(cp.get('include_malicious'))
        since = dict(cp.get('since') or {})
        bootstrapped = False
        wait = self.rate_wait(source)
        for eco in self.ecosystems(cp):
            mark = since.get(eco)
            if not mark:
                if bootstrapped:
                    result.errors.append(f'{eco}: first import waits for the next run.')
                    continue
                bootstrapped = True
                newest = self._bootstrap(source, eco, include_mal, result)
                since[eco] = newest or utc_key('1970-01-01T00:00:00Z')
                continue
            rows, res = self._changed(source, eco, mark)
            result.http_status = res.status_code
            for ts, osv_id in rows[:MAX_CHANGED_PER_RUN]:
                url = f'{self.base_url(source)}{quote(eco)}/{quote(osv_id)}.json'
                try:
                    data, _r = self.get_json(source, url, max_bytes=RECORD_MAX_BYTES, conditional=False,
                                             rate_wait=wait)
                    rec = parse_record(data, include_malicious=include_mal, base_url=self.base_url(source))
                except safe_http.RateLimitedError:
                    break
                except (P.ParseError, safe_http.DownloadError) as exc:
                    result.failed += 1
                    if len(result.errors) < 20:
                        result.errors.append(f'{eco}/{osv_id}: {exc}')
                    since[eco] = ts
                    continue
                if rec is not None:
                    result.records.append(rec)
                since[eco] = ts
            if len(rows) > MAX_CHANGED_PER_RUN:
                result.errors.append(f'{eco}: {len(rows) - MAX_CHANGED_PER_RUN} changed record(s) wait for the next '
                                     f'run.')
        cp['since'] = since
        return result
