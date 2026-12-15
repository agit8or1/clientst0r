"""The CVE List, CVE JSON 5 records from CVEProject/cvelistV5 (119.6,
SOURCES.md row 3). Terms: the CVE Program Terms of Use (reproduce MITRE's
copyright notice, do not modify the CVE record); the source's attribution
carries the notice.

Incremental sync with the repository's delta log (`cves/deltaLog.json`, the
CVEs created or updated in the last 30 days, newest first; checked
2026-12-13):

* each run reads the delta log (conditional: unchanged = 304) and queues the
  CVE ids of every entry newer than the stored `since` (its `fetchTime`);
* queued records are fetched one file each, `PAGE_FILES` per page and
  `max_pages` pages per run; the queue and `since` live in the checkpoint,
  so a stopped run resumes and a replay is idempotent;
* the file URL is derived from the CVE id and the configured repository
  (never taken from the log), so a self-hosted mirror works the same way;
* a missing or unreadable file counts as one failed record; it never stops
  the run.

The first run covers the delta log's 30 days; the history before that comes
from NVD, which republishes every CVE record (enable this source for the
CNA's own product and version data without NVD's delay). A full baseline
import of the daily release archive is not built.

This module turns the CNA container into an `advisory` (title, English
description, affected products with structured version ranges, CVSS of the
CNA, references, dates; state REJECTED = rejected). The CISA ADP container of
the same record is read by feeds.vulnrichment.
"""
from __future__ import annotations

from urllib.parse import urlsplit

from core import safe_http

from .. import http
from ..sources.connector import FeedConnector, Page
from .advisory_parse import cve5_cwes
from .base import FeedRecord
from .kev import _cve

GITHUB_RAW = 'https://raw.githubusercontent.com/CVEProject/cvelistV5/main'
PAGE_FILES = 100
MAX_QUEUE = 20000
RECORD_URL = 'https://www.cve.org/CVERecord?id='
NO_VERSION = ('', '*', '-', 'n/a', 'na', 'unspecified', 'unknown', 'all', 'various')
SKIP_SCHEMES = ('git',)       # commit hashes are not comparable versions
CVSS_KEYS = (('cvssV4_0', '4.0'), ('cvssV3_1', '3.1'), ('cvssV3_0', '3.0'), ('cvssV2_0', '2.0'))


def repo_base(source):
    """The raw-file base of the CVE List for `source`: GitHub's raw host for
    the github.com repository (or the Vulnrichment repository, whose data is
    the ADP container of the same records), else the source URL itself (a
    mirror with the repository layout)."""
    url = (source.url or '').rstrip('/')
    host = (urlsplit(url).hostname or '').lower()
    if host in ('github.com', 'www.github.com', 'raw.githubusercontent.com'):
        return GITHUB_RAW
    return url


def record_path(cve_id):
    """cves/<year>/<n>xxx/<id>.json (the repository layout)."""
    _cve_word, year, num = cve_id.split('-', 2)
    return f'cves/{year}/{int(num) // 1000}xxx/{cve_id}.json'


def _text(value, limit):
    return ' '.join(str(value or '').split())[:limit]


def _english(items):
    items = [d for d in items or () if isinstance(d, dict)]
    return next((d.get('value', '') for d in items if str(d.get('lang', '')).lower().startswith('en')),
                items[0].get('value', '') if items else '')


def version_ranges(versions):
    """CVE JSON 5 `versions` -> structured ranges (affected entries only).
    `changes` (unaffected gaps inside a range) are not modelled: the range is
    kept whole, so a gap version reads "potentially affected", never missed."""
    out = []
    for v in versions or ():
        if not isinstance(v, dict) or str(v.get('status') or '').lower() != 'affected':
            continue
        scheme = str(v.get('versionType') or '').strip().lower()
        if scheme in SKIP_SCHEMES:
            continue
        start = str(v.get('version') or '').strip()
        lt, lte = str(v.get('lessThan') or '').strip(), str(v.get('lessThanOrEqual') or '').strip()
        rng = {'scheme': scheme} if scheme else {}
        if lt or lte:
            bound = lt or lte
            if bound != '*' and ('*' in bound or ' ' in bound):
                continue     # unreadable bound ("log4j-core*"): left to the product's other records
            rng['introduced'] = '0' if start.lower() in NO_VERSION else start
            if lt and lt != '*':
                rng['fixed'] = lt
            elif lte and lte != '*':
                rng['last_affected'] = lte
        elif start.lower() in NO_VERSION:
            continue
        else:
            rng.update({'introduced': start, 'last_affected': start})
        out.append(rng)
    return out


def _cvss(metrics):
    for key, version in CVSS_KEYS:
        for m in metrics or ():
            data = m.get(key) if isinstance(m, dict) else None
            if isinstance(data, dict) and data.get('baseScore') is not None:
                return (data.get('baseScore'), version, _text(data.get('vectorString'), 200),
                        str(data.get('baseSeverity') or '').lower())
    return None, '', '', ''


def _affected(cna):
    out = []
    for a in (cna.get('affected') or ())[:200]:
        if not isinstance(a, dict):
            continue
        ranges = version_ranges(a.get('versions'))
        cpes = [c for c in a.get('cpes') or () if isinstance(c, str)]
        out.append({
            'vendor': _text(a.get('vendor'), 200), 'product': _text(a.get('product') or a.get('packageName'), 300),
            'cpe': cpes[0] if cpes else '', 'version_ranges': ranges,
            'fixed_versions': [r['fixed'] for r in ranges if r.get('fixed')],
            'components': [_text(m, 200) for m in (a.get('modules') or ())[:20]],
            'platform': _text(', '.join(str(p) for p in (a.get('platforms') or ())[:5]), 120),
        })
    return out


def normalize_record(doc):
    """A CVE JSON 5 record -> FeedRecord (advisory) from its CNA container."""
    meta = doc.get('cveMetadata') if isinstance(doc, dict) else None
    if not isinstance(meta, dict):
        raise ValueError('not a CVE JSON 5 record')
    cve_id = _cve(meta.get('cveId'))
    if not cve_id:
        raise ValueError('CVE record without a valid id')
    cna = (doc.get('containers') or {}).get('cna') or {}
    rejected = str(meta.get('state') or '').upper() == 'REJECTED'
    desc = _english(cna.get('rejectedReasons') if rejected else cna.get('descriptions'))
    score, version, vector, severity = _cvss(cna.get('metrics'))
    payload = {
        'cve': cve_id,
        'title': _text(cna.get('title'), 300) or _text(desc.split('. ')[0], 200) or cve_id,
        'description': str(desc or ''),
        'vendor': '', 'product': '',
        'severity': severity if severity in ('critical', 'high', 'medium', 'low') else '',
        'cvss_score': score, 'cvss_version': version if score is not None else '', 'cvss_vector': vector,
        'status': 'rejected' if rejected else 'published',
        'published_at': meta.get('datePublished'), 'modified_at': meta.get('dateUpdated'),
        'references': [r.get('url') for r in cna.get('references') or () if isinstance(r, dict) and r.get('url')],
        'affected': [] if rejected else _affected(cna),
    }
    cwes = cve5_cwes(cna)
    if cwes:
        payload['cwe_ids'] = cwes
    return FeedRecord('advisory', cve_id, payload, RECORD_URL + cve_id)


class CveListConnector(FeedConnector):
    key = 'cvelist'
    label = 'CVE List (CVE JSON 5)'
    kinds = ('vuln_catalog',)
    default_interval_minutes = 60
    supplies = ('advisory',)
    max_pages = 5
    extra_hosts = ('raw.githubusercontent.com',)
    custom_ok = True                  # a mirror with the repository layout

    def delta_log_url(self, source):
        return f'{repo_base(source)}/cves/deltaLog.json'

    def test_url(self, source):
        return self.delta_log_url(source)

    def extract(self, doc):
        """The raw item handed to normalize() for one fetched record, or None
        to skip it (no failure)."""
        return doc

    def _queue_from_log(self, source, checkpoint):
        url = self.delta_log_url(source)
        log, res = self.get_json(source, url, max_bytes=40 * 1024 * 1024, rate_wait=30)
        cp = http.remember_validators(checkpoint, url, res)
        if log is None:
            return [], cp, res
        if not isinstance(log, list):
            raise safe_http.DownloadError('The CVE delta log is not a list', health_reason='invalid_response')
        since = str(checkpoint.get('since') or '')
        newest, ids = since, []
        for entry in reversed(log):          # oldest first
            if not isinstance(entry, dict):
                continue
            fetched = str(entry.get('fetchTime') or '')
            if since and fetched <= since:
                continue
            newest = max(newest, fetched)
            for group in ('new', 'updated'):
                for change in entry.get(group) or ():
                    cve = _cve(change.get('cveId')) if isinstance(change, dict) else ''
                    if cve and cve not in ids:
                        ids.append(cve)
        cp['since'] = newest
        return ids, cp, res

    def fetch_page(self, source, checkpoint, cursor):
        queue = list(checkpoint.get('queue') or ())
        cp, status = {}, None
        if not queue:
            if cursor is not None:
                return Page(records=[], next_cursor=None, checkpoint={'queue': []})
            fresh, cp, res = self._queue_from_log(source, checkpoint)
            status = res.status_code
            if res.not_modified or not fresh:
                cp['queue'] = []
                return Page(records=[], next_cursor=None, checkpoint=cp, http_status=status or 304)
            queue = fresh[:MAX_QUEUE]
        base = repo_base(source)
        batch, rest = queue[:PAGE_FILES], queue[PAGE_FILES:]
        records = []
        for cve_id in batch:
            try:
                doc, res = self.get_json(source, f'{base}/{record_path(cve_id)}', conditional=False, rate_wait=30)
                status = res.status_code
            except safe_http.RateLimitedError:
                raise
            except (safe_http.DownloadError, ValueError) as exc:
                records.append({'_error': f'{cve_id}: {http.redact(exc)}'})
                continue
            item = self.extract(doc)
            if item is not None:
                records.append(item)
        cp['queue'] = rest
        return Page(records=records, next_cursor=1 if rest else None, checkpoint=cp, http_status=status)

    def normalize(self, raw):
        if isinstance(raw, dict) and '_error' in raw:
            raise ValueError(raw['_error'])
        return normalize_record(raw)

    @staticmethod
    def has_more(checkpoint):
        return bool((checkpoint or {}).get('queue'))


CONNECTOR = CveListConnector()
