"""NIST National Vulnerability Database, CVE API 2.0 (119.6, SOURCES.md row 2).

Terms: every page that shows NVD data carries the notice
"This product uses data from the NVD API but is not endorsed or certified by
the NVD." (`sources.builtin.NVD_NOTICE`, shown on the Intelligence sources
pages and with the source's records); NVD data is never presented as
modified by NVD.

API key: optional and free. It goes in the `apiKey` request header (checked
2026-12-13: the API answers "Invalid apiKey." to a wrong key in that header
and lists `apiKey` in its allowed headers), never in the URL. It is the
source's encrypted `credential` (auth mode "API key header").

Rate limits (NVD's documented limits): 5 requests per rolling 30 seconds
without a key, 50 with one. The connector paces its own requests (one per
6 s without a key, one per 0.6 s with one) on top of the shared per-host
token bucket, and polls no more often than every 2 hours (the source's
interval). A 403 / 429 answer is treated as "rate limited": the runner backs
off and nothing is retried hard.

Incremental sync, checkpointed (`IntelSource.checkpoint`):

* first run(s), "backfill": the whole catalog by `startIndex` pages of 2000,
  `max_pages` per run; the position is kept after every complete page, so a
  run that stops resumes there. When the last page is read, the catalog is
  current as of the backfill's start;
* afterwards, "incremental": `lastModStartDate` / `lastModEndDate` windows
  (sent as a pair; at most 120 days each, the API refuses longer), starting
  15 minutes before the last completed window (replays are idempotent),
  paged the same way.

Each CVE becomes one `advisory` record: English description, CVSS (v4.0,
then v3.1, v3.0, v2; NVD's primary score first), CPE configurations as
affected products with structured version ranges (vulnerable matches only;
the non-vulnerable platform of an AND configuration is kept as a
prerequisite), references, published / last modified, and vulnStatus
"Rejected" as status rejected. CISA KEV dates that NVD republishes are kept
as KEV signals. CWE ids (weaknesses) are kept as the advisory's `cwe_ids` signal.
"""
from __future__ import annotations

import time
from datetime import timedelta
from datetime import timezone as _dt_tz
from urllib.parse import urlencode

from django.utils import timezone

from core import safe_http

from ..sources.connector import FeedConnector, Page
from .advisory_parse import cwe_list
from .base import FeedRecord
from .kev import _cve

PAGE_SIZE = 2000
MAX_WINDOW = timedelta(days=120)
OVERLAP = timedelta(minutes=15)
INTERVAL_NO_KEY = 6.0        # 5 requests / 30 s
INTERVAL_KEY = 0.6           # 50 requests / 30 s
MAX_AFFECTED = 200
DETAIL_URL = 'https://nvd.nist.gov/vuln/detail/'
_UTC = _dt_tz.utc
CVSS_KEYS = (('cvssMetricV40', '4.0'), ('cvssMetricV31', '3.1'), ('cvssMetricV30', '3.0'), ('cvssMetricV2', '2.0'))


def _iso(dt):
    return dt.astimezone(_UTC).strftime('%Y-%m-%dT%H:%M:%S.000+00:00')


def _parse(value):
    from django.utils.dateparse import parse_datetime
    if not value:
        return None
    dt = parse_datetime(str(value))
    if dt is not None and timezone.is_naive(dt):
        dt = dt.replace(tzinfo=_UTC)
    return dt


def _cpe_parts(cpe):
    """(part, vendor, product, version) of a CPE 2.3 string."""
    parts = str(cpe or '').split(':')
    if len(parts) < 6 or parts[0] != 'cpe' or parts[1] != '2.3':
        return '', '', '', ''
    return parts[2], parts[3].replace('\\', ''), parts[4].replace('\\', ''), parts[5]


def _range(match):
    """Structured version range of one NVD cpeMatch (None = no usable
    version information)."""
    _part, _vendor, _product, version = _cpe_parts(match.get('criteria'))
    start_inc, start_exc = match.get('versionStartIncluding'), match.get('versionStartExcluding')
    end_exc, end_inc = match.get('versionEndExcluding'), match.get('versionEndIncluding')
    if start_inc or start_exc or end_exc or end_inc:
        rng = {'introduced': start_inc or start_exc or '0'}
        # A start *excluding* bound has no field of its own: kept as the (inclusive) start, so at most
        # one extra version is "potentially" affected, never one missed.
        if end_exc:
            rng['fixed'] = end_exc
        elif end_inc:
            rng['last_affected'] = end_inc
        return rng
    if version in ('*', '-', ''):
        return {'introduced': '0'}
    return {'introduced': version, 'last_affected': version}


def _affected(configurations):
    out, seen = [], set()
    for config in configurations or ():
        nodes = config.get('nodes') or ()
        platforms = []
        if str(config.get('operator') or '').upper() == 'AND':
            for node in nodes:
                for m in node.get('cpeMatch') or ():
                    if not m.get('vulnerable') and m.get('criteria'):
                        platforms.append(m['criteria'])
        for node in nodes:
            if node.get('negate'):
                continue
            for m in node.get('cpeMatch') or ():
                if not m.get('vulnerable'):
                    continue
                cpe = str(m.get('criteria') or '')
                part, vendor, product, _v = _cpe_parts(cpe)
                if not vendor:
                    continue
                rng = _range(m)
                key = (cpe, tuple(sorted(rng.items())), tuple(platforms[:5]))
                if key in seen:
                    continue
                seen.add(key)
                out.append({
                    'vendor': vendor.replace('_', ' '), 'product': product.replace('_', ' '), 'cpe': cpe,
                    'version_ranges': [rng], 'fixed_versions': [rng['fixed']] if rng.get('fixed') else [],
                    'configurations': [f'running on {p}' for p in platforms[:10]],
                    'platform': {'o': 'os', 'h': 'hardware', 'a': 'application'}.get(part, ''),
                })
                if len(out) >= MAX_AFFECTED:
                    return out
    return out


def _cvss(metrics):
    """(score, version, vector, severity) preferring the newest CVSS version
    and NVD's primary score."""
    for key, version in CVSS_KEYS:
        rows = (metrics or {}).get(key) or ()
        if not rows:
            continue
        row = next((r for r in rows if r.get('type') == 'Primary'), rows[0])
        data = row.get('cvssData') or {}
        severity = str(data.get('baseSeverity') or row.get('baseSeverity') or '').lower()
        return data.get('baseScore'), version, str(data.get('vectorString') or '')[:200], severity
    return None, '', '', ''


def normalize_cve(item):
    """One NVD `vulnerabilities[]` element -> FeedRecord (advisory)."""
    cve = item.get('cve') if isinstance(item, dict) else None
    if not isinstance(cve, dict):
        raise ValueError('not an NVD vulnerability object')
    cve_id = _cve(cve.get('id'))
    if not cve_id:
        raise ValueError('NVD record without a valid CVE id')
    desc = next((d.get('value', '') for d in cve.get('descriptions') or () if d.get('lang') == 'en'), '')
    score, version, vector, severity = _cvss(cve.get('metrics'))
    rejected = str(cve.get('vulnStatus') or '').lower() == 'rejected'
    payload = {
        'cve': cve_id,
        'title': str(cve.get('cisaVulnerabilityName') or '') or (desc.split('. ')[0][:200] if desc else cve_id),
        'description': desc,
        'severity': severity if severity in ('critical', 'high', 'medium', 'low') else '',
        'cvss_score': score, 'cvss_version': version if score is not None else '', 'cvss_vector': vector,
        'status': 'rejected' if rejected else 'published',
        'published_at': cve.get('published'), 'modified_at': cve.get('lastModified'),
        'references': [r.get('url') for r in cve.get('references') or () if isinstance(r, dict) and r.get('url')],
        'affected': [] if rejected else _affected(cve.get('configurations')),
    }
    cwes = cwe_list(d.get('value') for w in (cve.get('weaknesses') or ())[:50] if isinstance(w, dict)
                    for d in (w.get('description') or ())[:50] if isinstance(d, dict))
    if cwes:
        payload['cwe_ids'] = cwes
    if cve.get('cisaExploitAdd'):
        payload.update({'kev_listed': True, 'kev_date_added': cve.get('cisaExploitAdd'),
                        'kev_due_date': cve.get('cisaActionDue') or None, 'exploited': True})
        payload['remediation'] = str(cve.get('cisaRequiredAction') or '')
    return FeedRecord('advisory', cve_id, payload, DETAIL_URL + cve_id)


class NvdConnector(FeedConnector):
    key = 'nvd'
    label = 'NIST National Vulnerability Database (CVE API 2.0)'
    kinds = ('vuln_catalog',)
    default_interval_minutes = 120
    supplies = ('advisory',)
    max_pages = 5                    # 10,000 CVEs per run; the runner continues a backfill
    api_key_header = 'apiKey'
    custom_ok = True                 # an NVD-compatible API mirror

    def __init__(self, clock=time.monotonic, sleep=time.sleep):
        self._clock, self._sleep = clock, sleep
        self._last = None

    # --- pacing (NVD's documented limits) ---------------------------------------------------------------
    @staticmethod
    def interval(source):
        return INTERVAL_KEY if (source.credential or '').strip() and source.auth_mode == 'api_key' \
            else INTERVAL_NO_KEY

    def rate_per_minute(self, source):
        cap = 60.0 / self.interval(source)
        configured = source.rate_limit_per_minute
        return min(float(configured), cap) if configured else cap

    def _pace(self, source):
        if self._last is not None:
            wait = self.interval(source) - (self._clock() - self._last)
            if wait > 0:
                self._sleep(wait)
        self._last = self._clock()

    def _get(self, source, params):
        url = f'{source.url}?{urlencode(params)}'
        self._pace(source)
        try:
            data, res = self.get_json(source, url, conditional=False, rate_per_minute=self.rate_per_minute(source),
                                      rate_wait=30, max_bytes=80 * 1024 * 1024)
        except safe_http.RateLimitedError:
            raise
        except safe_http.DownloadError as exc:
            if exc.status_code in (403, 429):
                raise safe_http.RateLimitedError(f'NVD refused the request (HTTP {exc.status_code}): rate limit',
                                                 retry_after=60, status_code=exc.status_code) from None
            raise
        if not isinstance(data, dict) or not isinstance(data.get('vulnerabilities'), list):
            raise safe_http.DownloadError('NVD answer has no "vulnerabilities" list', health_reason='invalid_response')
        return data, res

    def test_url(self, source):
        return f'{source.url}?{urlencode({"resultsPerPage": 1, "startIndex": 0})}'

    # --- paging -------------------------------------------------------------------------------------------
    def fetch_page(self, source, checkpoint, cursor):
        now = timezone.now()
        start_index = int(cursor or 0)
        params = {'resultsPerPage': PAGE_SIZE, 'startIndex': start_index}
        cp = {}
        through = _parse(checkpoint.get('last_modified_through'))
        if through is None:
            # Backfill: the whole catalog, then incremental from the moment it started.
            started = checkpoint.get('backfill_started') or _iso(now)
            cp['backfill_started'] = started
            cp['mode'] = 'backfill'
        else:
            w_start = _parse(checkpoint.get('window_start')) or (through - OVERLAP)
            w_end = _parse(checkpoint.get('window_end')) or min(now, w_start + MAX_WINDOW)
            cp.update({'mode': 'incremental', 'window_start': _iso(w_start), 'window_end': _iso(w_end)})
            params.update({'lastModStartDate': _iso(w_start), 'lastModEndDate': _iso(w_end)})
        data, res = self._get(source, params)
        rows = data['vulnerabilities']
        total = int(data.get('totalResults') or 0)
        next_index = start_index + len(rows)
        if rows and next_index < total:
            return Page(records=rows, next_cursor=next_index, checkpoint=cp, http_status=res.status_code)
        # The query is complete.
        if through is None:
            cp = {'mode': 'incremental', 'last_modified_through': cp['backfill_started'],
                  'backfill_started': None, 'window_start': None, 'window_end': None}
            return Page(records=rows, next_cursor=None, checkpoint=cp, http_status=res.status_code)
        w_end = _parse(cp['window_end'])
        cp = {'mode': 'incremental', 'last_modified_through': cp['window_end'], 'window_start': None,
              'window_end': None}
        more = w_end < now - OVERLAP     # a long gap: continue with the next 120-day window
        return Page(records=rows, next_cursor=0 if more else None, checkpoint=cp, http_status=res.status_code)

    def fetch(self, source, checkpoint):
        result = super().fetch(source, checkpoint)
        for k in [k for k, v in result.checkpoint.items() if v is None]:
            result.checkpoint.pop(k)
        return result

    def normalize(self, raw):
        return normalize_cve(raw)

    @staticmethod
    def has_more(checkpoint):
        return bool((checkpoint or {}).get('cursor') is not None or (checkpoint or {}).get('mode') == 'backfill')


CONNECTOR = NvdConnector()
