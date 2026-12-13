"""CERT/CC Vulnerability Notes (119.7), public JSON API without login (the
separate VINCE participant API is not used).

    {base}{year}/{month}/summary/     notes published in a month
    {base}{id}/                       one note (title, overview, CVE ids, dates, references)
    {base}{id}/vendors/vuls/          vendor status per CVE (Affected / Not Affected / Unknown)

Each run reads the summaries of the current and the previous month and
fetches the notes not seen yet (at most `MAX_NOTES_PER_RUN`; the rest wait
for the next run). A note becomes one advisory (`VU#<id>`) with its CVE
ids; the vendor statuses are recorded as text in the description (never as
affected product ranges: CERT/CC names vendors, not products and
versions, so these records never confirm a customer match on their own).
"""
from __future__ import annotations

import re
from datetime import datetime, timezone as dt_timezone

from core import safe_http

from ..sources.connector import FeedConnector
from . import advisory_parse as P
from .base import FeedRecord, FetchResult

MAX_NOTES_PER_RUN = 30
SEEN_LIMIT = 3000
_ID_RE = re.compile(r'(\d{3,8})')
VENDOR_STATUS = {'affected': 'Affected', 'not affected': 'Not affected', 'unknown': 'Unknown'}


def note_ids(summary):
    """Note numbers from a monthly summary (a list of "VU#123456" strings or
    of objects with vuid / idnumber), newest last."""
    data = summary
    if isinstance(data, dict):
        data = data.get('notes') if isinstance(data.get('notes'), list) else []
    out = []
    for n in P.as_list(data, 5000):
        if isinstance(n, dict):
            n = n.get('idnumber') or n.get('vuid') or ''
        m = _ID_RE.search(P.text(n, 40))
        if m and m.group(1) not in out:
            out.append(m.group(1))
    return out


def parse_note(note, vendor_rows=None, *, base_url=''):
    """One note (+ its vendor status rows) -> advisory FeedRecord, or
    ParseError."""
    note = P.as_dict(note)
    m = _ID_RE.search(P.text(note.get('idnumber') or note.get('vuid'), 40))
    if not m:
        raise P.ParseError('note without an id')
    vid = m.group(1)
    cves = []
    for c in P.as_list(note.get('cveids'), 200):
        c = P.text(c, 30).upper()
        if P.CVE_RE.fullmatch(c) and c not in cves:
            cves.append(c)
    statuses = {}
    for row in P.as_list(vendor_rows, 5000):
        row = P.as_dict(row)
        vendor = P.text(row.get('vendor') or row.get('vendor_name') or row.get('name'), 120)
        st = VENDOR_STATUS.get(P.text(row.get('status'), 30).lower())
        if vendor and st:
            statuses.setdefault(st, [])
            if vendor not in statuses[st]:
                statuses[st].append(vendor)
    desc = P.clean_text(note.get('overview') or note.get('clean_desc'), 8000)
    lines = [f'{st}: {", ".join(sorted(v)[:40])}' for st, v in sorted(statuses.items())]
    if lines:
        desc = (desc + '\nVendor status (CERT/CC): ' + '; '.join(lines))[:10000]
    refs = P.http_urls(P.as_list(note.get('public'), 100))
    page = f'https://www.kb.cert.org/vuls/id/{vid}'
    payload = {
        'cve_ids': cves, 'aliases': [f'VU#{vid}'],
        'title': P.clean_text(note.get('name'), 300) or f'VU#{vid}',
        'description': desc,
        'remediation': P.clean_text(' '.join(x for x in (P.text(note.get('resolution'), 4000),
                                                         P.text(note.get('workarounds'), 4000)) if x), 4000),
        'published_at': P.iso(note.get('publicdate') or note.get('datefirstpublished') or note.get('datecreated')),
        'modified_at': P.iso(note.get('dateupdated')),
        'revision': P.text(note.get('revision'), 40),
        'references': [page] + [r for r in refs if r != page],
    }
    return FeedRecord('advisory', f'VU#{vid}', payload, raw_ref=page)


class CertCcConnector(FeedConnector):
    key = 'certcc'
    label = 'CERT/CC Vulnerability Notes'
    kinds = ('cert', 'custom')
    supplies = ('advisory',)
    default_interval_minutes = 720

    def base(self, source):
        return source.url if source.url.endswith('/') else source.url + '/'

    def test_url(self, source):
        now = datetime.now(dt_timezone.utc)
        return f'{self.base(source)}{now.year}/{now.month}/summary/'

    def rate_wait(self, source):
        rate = getattr(source, 'rate_limit_per_minute', None) or 30
        return min(60.0 / rate * 1.5, 30.0)

    def months(self, now=None):
        now = now or datetime.now(dt_timezone.utc)
        prev = (now.year - 1, 12) if now.month == 1 else (now.year, now.month - 1)
        return [prev, (now.year, now.month)]

    def fetch(self, source, checkpoint):
        cp = dict(checkpoint or {})
        result = FetchResult(checkpoint=cp)
        seen = dict(cp.get('seen') or {})
        wait = self.rate_wait(source)
        base = self.base(source)
        todo = []
        for year, month in self.months():
            data, res = self.get_json(source, f'{base}{year}/{month}/summary/', conditional=False, rate_wait=wait)
            result.http_status = res.status_code
            todo.extend(i for i in note_ids(data) if i not in seen and i not in todo)
        for vid in todo[:MAX_NOTES_PER_RUN]:
            try:
                note, _r = self.get_json(source, f'{base}{vid}/', conditional=False, rate_wait=wait)
                try:
                    vendors, _r2 = self.get_json(source, f'{base}{vid}/vendors/vuls/', conditional=False,
                                                 rate_wait=wait)
                except safe_http.RateLimitedError:
                    raise
                except safe_http.DownloadError:
                    vendors = []   # the note is still useful without vendor statuses
                rec = parse_note(note, vendors, base_url=base)
            except safe_http.RateLimitedError:
                result.errors.append('Rate limit reached; the remaining notes wait for the next run.')
                break
            except (P.ParseError, safe_http.DownloadError) as exc:
                result.failed += 1
                if len(result.errors) < 20:
                    result.errors.append(f'VU#{vid}: {exc}')
                continue   # not marked seen: read again next run
            result.records.append(rec)
            seen[vid] = rec.payload.get('modified_at') or 'seen'
        if len(todo) > MAX_NOTES_PER_RUN:
            result.errors.append(f'{len(todo) - MAX_NOTES_PER_RUN} note(s) wait for the next run.')
        while len(seen) > SEEN_LIMIT:
            seen.pop(next(iter(seen)))
        cp['seen'] = seen
        return result
