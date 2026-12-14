"""GitHub Advisory Database, global advisories REST API (119.7).

`GET https://api.github.com/advisories?type=reviewed&sort=updated&direction=asc
&per_page=100&modified=>=<since>`: the cursor is the `updated_at` of the
last advisory read (records with the same time are read again, which the
store treats as unchanged). A token (bearer, stored encrypted on the
source) raises GitHub's limit from 60 to 5000 requests per hour; without
one the run reads what the rate limit allows and continues next time. The
OSV export already contains these advisories, so an install may enable
either. Nothing about customers is sent: the query names only a date.
"""
from __future__ import annotations

import re
from urllib.parse import quote, urlsplit

from core import safe_http

from ..sources.connector import FeedConnector
from . import advisory_parse as P
from .base import FeedRecord, FetchResult
from .csaf import utc_key
from .osv import excluded

MAX_PAGES = 10
PER_PAGE = 100
_GHSA_RE = re.compile(r'^GHSA(-[23456789cfghjmpqrvwx]{4}){3}$')
SEVERITY = ('critical', 'high', 'medium', 'low')
ECOSYSTEM_PURL = {'pip': 'pypi', 'npm': 'npm', 'maven': 'maven', 'nuget': 'nuget', 'go': 'golang',
                  'rust': 'cargo', 'rubygems': 'gem', 'composer': 'composer', 'erlang': 'hex', 'pub': 'pub',
                  'swift': 'swift'}


def _cvss(adv):
    for c in (P.dget(adv, 'cvss_severities', 'cvss_v4'), P.dget(adv, 'cvss_severities', 'cvss_v3'),
              adv.get('cvss')):
        c = P.as_dict(c)
        score = c.get('score')
        if isinstance(score, (int, float)) and not isinstance(score, bool) and 0 < score <= 10:
            vector = P.text(c.get('vector_string'), 200)
            m = re.match(r'^CVSS:(\d\.\d)/', vector)
            return float(score), (m.group(1) if m else ''), vector
    return None


def parse_advisory(adv):
    """One REST advisory -> advisory FeedRecord, None when excluded, or
    ParseError."""
    adv = P.as_dict(adv)
    gid = P.text(adv.get('ghsa_id'), 40)
    if not _GHSA_RE.match(gid):
        raise P.ParseError('advisory without a valid GHSA id')
    if excluded(gid):
        return None
    cves = []
    cve = P.text(adv.get('cve_id'), 30).upper()
    if P.CVE_RE.fullmatch(cve):
        cves.append(cve)
    aliases = []
    for ident in P.as_list(adv.get('identifiers'), 20):
        v = P.text(P.as_dict(ident).get('value'), 120)
        if P.CVE_RE.fullmatch(v):
            if v.upper() not in cves:
                cves.append(v.upper())
        elif v and v != gid and v not in aliases:
            aliases.append(v)
    affected = []
    for vuln in P.as_list(adv.get('vulnerabilities'), 500):
        vuln = P.as_dict(vuln)
        pkg = P.as_dict(vuln.get('package'))
        eco, name = P.text(pkg.get('ecosystem'), 40).lower(), P.text(pkg.get('name'), 300)
        if not name:
            continue
        ptype = ECOSYSTEM_PURL.get(eco)
        purl = f'pkg:{ptype}/{quote(name.replace(":", "/") if ptype == "maven" else name, safe="/@")}' \
            if ptype else ''
        scheme = P.scheme_for(ecosystem=eco, purl=purl)
        ranges = P.constraint_ranges(vuln.get('vulnerable_version_range'), scheme)
        patched = vuln.get('first_patched_version')
        if isinstance(patched, dict):
            patched = patched.get('identifier')
        fixed = P.text(patched, 80)
        affected.append({'vendor': eco, 'product': name, 'purl': purl, 'version_ranges': ranges,
                         'fixed_versions': [fixed] if fixed else [],
                         'components': [P.text(f, 200) for f in P.as_list(vuln.get('vulnerable_functions'), 50)
                                        if P.text(f, 200)]})
    sev = P.text(adv.get('severity'), 20).lower()
    payload = {
        'cve_ids': cves, 'aliases': aliases,
        'title': P.clean_text(adv.get('summary'), 300) or gid,
        'description': P.clean_text(adv.get('description'), 10000),
        'severity': sev if sev in SEVERITY else '',
        'status': 'withdrawn' if adv.get('withdrawn_at') else 'published',
        'published_at': P.iso(adv.get('published_at')),
        'modified_at': P.iso(adv.get('updated_at')),
        'references': P.http_urls(P.as_list(adv.get('references'), 200)),
        'affected': affected,
    }
    if any(a['fixed_versions'] for a in affected):
        payload['patch_available'] = True
    best = _cvss(adv)
    if best:
        payload['cvss_score'], payload['cvss_version'], payload['cvss_vector'] = best
    html_url = P.text(adv.get('html_url'), 500)
    return FeedRecord('advisory', gid, payload,
                      raw_ref=html_url if urlsplit(html_url).hostname == 'github.com' else '')


class GhsaConnector(FeedConnector):
    key = 'ghsa'
    label = 'GitHub Advisory Database'
    kinds = ('ecosystem', 'custom')
    supplies = ('advisory',)
    default_interval_minutes = 360

    def test_url(self, source):
        return source.url.rstrip('/') + '?per_page=1'

    def rate_wait(self, source):
        rate = getattr(source, 'rate_limit_per_minute', None) or 30
        return min(60.0 / rate * 1.5, 30.0)

    def page_url(self, source, since):
        url = f'{source.url.rstrip("/")}?type=reviewed&sort=updated&direction=asc&per_page={PER_PAGE}'
        if since:
            url += '&modified=' + quote(f'>={since}', safe='')
        return url

    def fetch(self, source, checkpoint):
        cp = dict(checkpoint or {})
        result = FetchResult(checkpoint=cp)
        since = P.text(cp.get('since'), 40)
        headers = {'Accept': 'application/vnd.github+json', 'X-GitHub-Api-Version': '2022-11-28'}
        if not (source.credential or '').strip():
            result.errors.append('No token: GitHub allows 60 requests per hour; the run continues next time.')
        for _n in range(MAX_PAGES):
            try:
                data, res = self.get_json(source, self.page_url(source, since), headers=headers, conditional=False,
                                          rate_wait=self.rate_wait(source))
            except safe_http.RateLimitedError:
                if not result.records:
                    raise
                result.errors.append('Rate limit reached; the rest waits for the next run.')
                break
            result.http_status = res.status_code
            if not isinstance(data, list):
                raise P.ParseError('GitHub returned something other than a list of advisories')
            newest = since
            for adv in data[:PER_PAGE]:
                try:
                    rec = parse_advisory(adv)
                except P.ParseError as exc:
                    result.failed += 1
                    if len(result.errors) < 20:
                        result.errors.append(str(exc))
                    continue
                stamp = utc_key(P.as_dict(adv).get('updated_at'))
                if stamp and stamp > newest:
                    newest = stamp
                if rec is not None:
                    result.records.append(rec)
            if len(data) < PER_PAGE or newest == since:
                since = newest
                break   # last page, or a full page sharing one time (read again next run)
            since = newest
        cp['since'] = since
        return result
