"""FIRST Exploit Prediction Scoring System (119.6, SOURCES.md row 4).

EPSS is published freely; FIRST asks for attribution (the source's
attribution text). FIRST says its API is for single or small-batch lookups,
so the sync reads the daily bulk file instead
(`epss_scores-current.csv.gz`, a redirect to the dated file; first line
`#model_version:...,score_date:...`, then `cve,epss,percentile`):

* conditional request (an unchanged file answers 304), and no parse when the
  score date equals the stored one;
* **score only, never a threat**: rows are kept only for CVEs that already
  have a threat (described by another source), and the store skips any
  other score-only signal as well; EPSS never creates a threat or a match;
* write reduction: a CVE whose stored EPSS probability moved less than
  `MIN_PROBABILITY_CHANGE` and percentile less than `MIN_PERCENTILE_CHANGE`
  is not rewritten, unless its stored score is older than
  `REFRESH_DAYS`. Material-change thresholds for reassessment are 119.12's.
"""
from __future__ import annotations

import csv
import io
from datetime import date, timedelta

from core import safe_http

from .. import http
from ..sources.connector import FeedConnector, Page
from .base import FeedRecord
from .kev import _cve

MIN_PROBABILITY_CHANGE = 0.005
MIN_PERCENTILE_CHANGE = 0.01
REFRESH_DAYS = 7
MAX_COMPRESSED = 50 * 1024 * 1024
MAX_DECOMPRESSED = 300 * 1024 * 1024
FIRST_URL = 'https://www.first.org/epss/'


def parse_header(line):
    """{'model_version', 'score_date'} of the file's first comment line."""
    out = {}
    for part in line.lstrip('#').strip().split(','):
        k, _, v = part.partition(':')
        if k.strip() in ('model_version', 'score_date'):
            out[k.strip()] = v.strip()
    return out


def _known_cves():
    from ..models import Threat
    return set(Threat.objects.filter(canonical_key__startswith='CVE-').values_list('canonical_key', flat=True))


def _stored(source):
    from ..models import Advisory
    out = {}
    for key, signals in Advisory.objects.filter(intel_source=source).values_list('key', 'signals').iterator():
        out[key] = signals or {}
    return out


def _changed(stored, prob, pct, score_day):
    if not stored or stored.get('epss_probability') is None:
        return True
    try:
        when = date.fromisoformat(str(stored.get('epss_date') or '')[:10])
    except ValueError:
        return True
    if score_day and when <= score_day - timedelta(days=REFRESH_DAYS):
        return True
    return (abs(float(stored['epss_probability']) - prob) >= MIN_PROBABILITY_CHANGE
            or abs(float(stored.get('epss_percentile') or 0) - pct) >= MIN_PERCENTILE_CHANGE)


def read_scores(fh, source, checkpoint):
    """(header, rows to emit) from an open text stream of the CSV."""
    first = fh.readline()
    if not first.startswith('#'):
        raise safe_http.DownloadError('The EPSS file has no "#model_version" header', health_reason='invalid_response')
    header = parse_header(first)
    score_date = header.get('score_date', '')[:10]
    if not score_date:
        raise safe_http.DownloadError('The EPSS file has no score date', health_reason='invalid_response')
    if score_date == checkpoint.get('score_date'):
        return header, []
    try:
        score_day = date.fromisoformat(score_date)
    except ValueError:
        raise safe_http.DownloadError('The EPSS score date is not a date', health_reason='invalid_response') from None
    known, stored = _known_cves(), _stored(source)
    reader = csv.reader(fh)
    columns = [c.strip().lower() for c in next(reader, [])]
    if columns[:3] != ['cve', 'epss', 'percentile']:
        raise safe_http.DownloadError('Unexpected EPSS columns', health_reason='invalid_response')
    rows = []
    for row in reader:
        if len(row) < 3:
            continue
        cve = _cve(row[0])
        if not cve or cve not in known:
            continue
        try:
            prob, pct = float(row[1]), float(row[2])
        except ValueError:
            rows.append({'_error': f'{cve}: unreadable score'})
            continue
        if _changed(stored.get(cve), prob, pct, score_day):
            rows.append({'cve': cve, 'epss': prob, 'percentile': pct, 'date': score_date})
    return header, rows


class EpssConnector(FeedConnector):
    key = 'epss'
    label = 'FIRST EPSS'
    kinds = ('scoring',)
    default_interval_minutes = 1440
    supplies = ('threat_signal',)
    max_pages = 1
    custom_ok = True              # a mirror of the daily file

    def fetch_page(self, source, checkpoint, cursor):
        with self.download(source, source.url, decompress='auto', max_bytes=MAX_COMPRESSED,
                           max_decompressed_bytes=MAX_DECOMPRESSED) as res:
            cp = http.remember_validators(checkpoint, source.url, res)
            if res.not_modified:
                return Page(not_modified=True, http_status=res.status_code or 304)
            with open(res.path, 'rb') as raw:
                header, rows = read_scores(io.TextIOWrapper(raw, encoding='utf-8', errors='replace'), source,
                                           checkpoint)
        cp.update({'score_date': header.get('score_date', '')[:10], 'model_version': header.get('model_version', '')[:60]})
        return Page(records=rows, checkpoint=cp, http_status=res.status_code)

    def normalize(self, raw):
        if '_error' in raw:
            raise ValueError(raw['_error'])
        return FeedRecord('threat_signal', raw['cve'], {
            'cve': raw['cve'], 'epss_probability': raw['epss'], 'epss_percentile': raw['percentile'],
            'epss_date': raw['date']}, FIRST_URL)


CONNECTOR = EpssConnector()
