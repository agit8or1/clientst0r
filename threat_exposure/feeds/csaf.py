"""CSAF 2.0 / VEX provider feeds (119.7): one parser and one connector for
every CSAF provider (Red Hat, Siemens ProductCERT, Microsoft's CSAF
directory through feeds.msrc, and any administrator-added provider).

Discovery (OASIS CSAF 2.0 section 7): the source URL is the provider's
`provider-metadata.json`. Its distributions are followed:

* directory distributions (`directory_url`): `changes.csv` ("path","time",
  newest first) gives the documents changed since the checkpoint;
* ROLIE distributions (`rolie.feeds[].url`): the feed's entries (`updated`,
  `content.src` / `link[rel=self]`).

Every URL must stay on the source's host (no document is fetched from a host
the provider metadata names elsewhere); document paths must be relative,
end in `.json` and never climb out of the distribution directory.
Documents marked TLP AMBER / RED are skipped (only TLP:CLEAR / WHITE or
unmarked documents are public). Each run takes at most
`MAX_DOCUMENTS_PER_RUN` documents, oldest change first, and the checkpoint
(per distribution: last processed time and path) moves only past documents
that were read, so a large backlog is worked off over several runs. A first
run looks back `INITIAL_WINDOW_DAYS`.

One advisory per CSAF document (`source_record_id` = `tracking.id`): the
CVEs of its vulnerabilities, the product tree flattened (vendor, product
family / name, version or version range, CPE, package URL, relationships
as component-of-platform), product status per VEX rules (known affected
and first / last affected become affected products with exact versions or
ranges; fixed versions become `fixed_versions`; known not affected and
under investigation are never listed as affected), CVSS (highest base
score), aggregate severity, exploitation flags (`Exploited:Yes` in an
exploit_status threat), remediations (vendor fix, mitigation, workaround)
and revision.

Integrity (119.7): every document's checksum is checked where the provider
publishes one: the hash links of a ROLIE entry, else `<document>.sha256` and
then `<document>.sha512` next to it (CSAF requirement 18/19). A mismatch, or
an unreadable checksum file, rejects the document (counted as failed, the
stored advisory is kept); a provider that publishes no checksum is accepted
over HTTPS from its own host and counted as unverified in the checkpoint
(`integrity`). OpenPGP signatures (`.asc`) are not verified: no OpenPGP
library is in the dependency set (adding one is an owner decision).
"""
from __future__ import annotations

import csv
import hashlib
import hmac
import io
import re
import posixpath
from datetime import datetime, timedelta, timezone as dt_timezone
from urllib.parse import unquote, urljoin, urlsplit

from core import safe_http

from ..sources.connector import FeedConnector
from . import advisory_parse as P
from .base import FeedRecord, FetchResult

MAX_DOCUMENTS_PER_RUN = 200
INITIAL_WINDOW_DAYS = 365
DOCUMENT_MAX_BYTES = 16 * 1024 * 1024
INDEX_MAX_BYTES = 32 * 1024 * 1024
MAX_PRODUCTS = 20000
MAX_DEPTH = 40
PUBLIC_TLP = ('', 'WHITE', 'CLEAR')
SEVERITY_WORDS = {'critical': 'critical', 'important': 'high', 'high': 'high', 'moderate': 'medium',
                  'medium': 'medium', 'low': 'low'}
REMEDIATION_LABELS = {'vendor_fix': 'Vendor fix', 'mitigation': 'Mitigation', 'workaround': 'Workaround',
                      'none_available': 'No fix available', 'no_fix_planned': 'No fix planned',
                      'optional_patch': 'Optional patch'}
HASH_MAX_BYTES = 4096
HASH_RE = re.compile(r'^\s*([0-9a-fA-F]{64}|[0-9a-fA-F]{128})(?:\s|$)')
JSON_TYPES = frozenset({'application/json', 'text/json', 'text/plain', 'application/octet-stream'})
HASH_TYPES = frozenset({'text/plain', 'application/octet-stream', 'application/json'})
AFFECTED_STATUSES = ('known_affected', 'first_affected', 'last_affected')
FIXED_STATUSES = ('fixed', 'first_fixed')


def utc_key(value):
    """Sortable UTC ISO text of a timestamp ('' when unreadable)."""
    s = P.iso(value)
    if not s:
        return ''
    try:
        dt = datetime.fromisoformat(s)
    except ValueError:
        return s[:10]
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=dt_timezone.utc)
    return dt.astimezone(dt_timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')


# --- the product tree -----------------------------------------------------------------------------------------

def _helper(obj):
    h = P.as_dict(P.as_dict(obj).get('product_identification_helper'))
    cpe = P.text(h.get('cpe'), 500)
    purl = P.text(h.get('purl'), 500)
    return cpe, purl


def flatten_products(tree):
    """{product_id: {name, vendor, product, version, version_range, cpe, purl,
    platform, component}} of a CSAF product tree (bounded depth and size)."""
    tree = P.as_dict(tree)
    out = {}
    stack = [(b, {}, 0) for b in reversed(P.as_list(tree.get('branches'), 5000))]
    while stack and len(out) < MAX_PRODUCTS:
        branch, ctx, depth = stack.pop()
        branch = P.as_dict(branch)
        if not branch or depth > MAX_DEPTH:
            continue
        ctx = dict(ctx)
        cat, name = P.text(branch.get('category'), 40), P.text(branch.get('name'), 300)
        if cat == 'vendor':
            ctx['vendor'] = name
        elif cat == 'product_family':
            ctx['family'] = name
        elif cat == 'product_name':
            ctx['product'] = name
        elif cat == 'product_version':
            ctx['version'] = name
        elif cat == 'product_version_range':
            ctx['version_range'] = name
        elif cat == 'architecture':
            ctx['arch'] = name
        product = P.as_dict(branch.get('product'))
        pid = P.text(product.get('product_id'), 300)
        if pid:
            cpe, purl = _helper(product)
            out[pid] = {'name': P.text(product.get('name'), 300), 'vendor': ctx.get('vendor', ''),
                        'product': ctx.get('product') or ctx.get('family', '') or _purl_name(purl),
                        'version': _purl_version(purl) or ctx.get('version', ''),
                        'version_range': ctx.get('version_range', ''), 'cpe': cpe, 'purl': purl, 'platform': '',
                        'component': ''}
        for child in reversed(P.as_list(branch.get('branches'), 5000)):
            stack.append((child, ctx, depth + 1))
    for fpn in P.as_list(tree.get('full_product_names'), 5000):
        fpn = P.as_dict(fpn)
        pid = P.text(fpn.get('product_id'), 300)
        if pid and pid not in out and len(out) < MAX_PRODUCTS:
            cpe, purl = _helper(fpn)
            nm = P.text(fpn.get('name'), 300)
            out[pid] = {'name': nm, 'vendor': '', 'product': nm, 'version': '', 'version_range': '', 'cpe': cpe,
                        'purl': purl, 'platform': '', 'component': ''}
    for rel in P.as_list(tree.get('relationships'), MAX_PRODUCTS):
        rel = P.as_dict(rel)
        fpn = P.as_dict(rel.get('full_product_name'))
        pid = P.text(fpn.get('product_id'), 300)
        if not pid or pid in out or len(out) >= MAX_PRODUCTS:
            continue
        comp = out.get(P.text(rel.get('product_reference'), 300)) or {}
        plat = out.get(P.text(rel.get('relates_to_product_reference'), 300)) or {}
        info = dict(comp) if comp else {'name': P.text(fpn.get('name'), 300), 'vendor': '', 'product': '',
                                        'version': '', 'version_range': '', 'cpe': '', 'purl': ''}
        info['name'] = P.text(fpn.get('name'), 300) or info.get('name', '')
        info['platform'] = (plat.get('product') or plat.get('name') or '')[:120]
        info['component'] = comp.get('product') or comp.get('name') or ''
        if not info.get('vendor'):
            info['vendor'] = plat.get('vendor', '')
        out[pid] = info
    return out


def _purl_name(purl):
    base = _base_purl(purl)
    return unquote(base.rsplit('/', 1)[-1])[:200] if base.count('/') >= 1 else ''


def _base_purl(purl):
    return purl.split('?', 1)[0].split('#', 1)[0].split('@', 1)[0] if purl else ''


def _purl_version(purl):
    """Version of a package URL, with the rpm epoch qualifier as `epoch:`."""
    if '@' not in purl:
        return ''
    rest = purl.split('@', 1)[1].split('#', 1)[0]
    version, _, query = rest.partition('?')
    epoch = next((q[6:] for q in query.split('&') if q.startswith('epoch=')), '')
    version = unquote(version)
    if epoch.isdigit() and epoch != '0' and ':' not in version:
        version = f'{epoch}:{version}'
    return version[:80]


# --- one document -----------------------------------------------------------------------------------------------

def _best_score(vulns):
    best = None
    for v in vulns:
        for sc in P.as_list(P.as_dict(v).get('scores'), 200):
            sc = P.as_dict(sc)
            for key in ('cvss_v3', 'cvss_v4', 'cvss_v2'):
                c = P.as_dict(sc.get(key))
                score = c.get('baseScore')
                if isinstance(score, (int, float)) and not isinstance(score, bool) and 0 <= score <= 10:
                    if best is None or score > best[0]:
                        best = (float(score), P.text(c.get('version'), 8) or key[-2:].replace('v', ''),
                                P.text(c.get('vectorString'), 200))
    return best


def parse_document(doc, *, doc_url='', vendor_hint=''):
    """A CSAF 2.0 JSON document -> one advisory FeedRecord, None for a
    non-public (TLP AMBER / RED) document, or ParseError."""
    doc = P.as_dict(doc)
    meta = P.as_dict(doc.get('document'))
    if not meta:
        raise P.ParseError('not a CSAF document (no "document" object)')
    if P.text(meta.get('csaf_version'), 8) not in ('2.0', '2.1'):
        raise P.ParseError('unsupported CSAF version')
    tracking = P.as_dict(meta.get('tracking'))
    tid = P.text(tracking.get('id'), 200)
    if not tid:
        raise P.ParseError('CSAF document without tracking.id')
    tlp = P.text(P.dget(meta, 'distribution', 'tlp', 'label'), 20).upper()
    if tlp not in PUBLIC_TLP:
        return None
    category = P.text(meta.get('category'), 60)
    vulns = P.as_list(doc.get('vulnerabilities'), 2000)
    products = flatten_products(doc.get('product_tree'))

    notes = {P.text(P.as_dict(n).get('category'), 30): P.as_dict(n).get('text') for n in
             P.as_list(meta.get('notes'), 100)}
    description = next((P.clean_text(notes[k], 10000) for k in ('summary', 'description', 'general')
                        if notes.get(k)), '')
    cves, aliases = [], []
    if not P.CVE_RE.fullmatch(tid):
        aliases.append(tid)
    for a in P.as_list(tracking.get('aliases'), 50):
        a = P.text(a, 200)
        if a and a not in aliases:
            aliases.append(a)
    exploited = False
    affected_ids, fixed_ids = [], []
    remediation, patch_available = [], False
    refs = [P.as_dict(r).get('url') for r in P.as_list(meta.get('references'), 200)]
    for v in vulns:
        v = P.as_dict(v)
        cve = P.text(v.get('cve'), 30).upper()
        if P.CVE_RE.fullmatch(cve) and cve not in cves:
            cves.append(cve)
        for i in P.as_list(v.get('ids'), 20):
            t = P.text(P.as_dict(i).get('text'), 200)
            if t and t not in aliases and t not in cves:
                aliases.append(t)
        if not description:
            vnotes = [P.as_dict(n).get('text') for n in P.as_list(v.get('notes'), 50)
                      if P.text(P.as_dict(n).get('category'), 30) in ('description', 'summary')]
            if vnotes:
                description = P.clean_text(vnotes[0], 10000)
        status = P.as_dict(v.get('product_status'))
        for st in AFFECTED_STATUSES:
            affected_ids.extend(P.text(x, 300) for x in P.as_list(status.get(st), MAX_PRODUCTS))
        for st in FIXED_STATUSES:
            fixed_ids.extend(P.text(x, 300) for x in P.as_list(status.get(st), MAX_PRODUCTS))
        for t in P.as_list(v.get('threats'), 200):
            t = P.as_dict(t)
            if P.text(t.get('category'), 30) == 'exploit_status' and \
                    'exploited:yes' in P.text(t.get('details'), 500).lower().replace(' ', ''):
                exploited = True
        for r in P.as_list(v.get('remediations'), 500):
            r = P.as_dict(r)
            cat = P.text(r.get('category'), 30)
            if cat == 'vendor_fix':
                patch_available = True
            label = REMEDIATION_LABELS.get(cat)
            line = ' '.join(x for x in (P.clean_text(r.get('details'), 300), P.text(r.get('url'), 500)) if x)
            if label and line and f'{label}: {line}' not in remediation and len(remediation) < 30:
                remediation.append(f'{label}: {line}')
        refs.extend(P.as_dict(r).get('url') for r in P.as_list(v.get('references'), 200))

    affected = _affected(products, affected_ids, fixed_ids, category, vendor_hint)
    best = _best_score(vulns)
    sev_text = P.text(P.dget(meta, 'aggregate_severity', 'text'), 40).lower()
    payload = {
        'cve_ids': cves, 'aliases': aliases[:100],
        'title': P.clean_text(meta.get('title'), 300) or tid,
        'description': description,
        'remediation': '\n'.join(remediation)[:4000],
        'vendor': (affected[0]['vendor'] if affected and affected[0]['vendor'] else
                   P.text(P.dget(meta, 'publisher', 'name'), 120) or vendor_hint),
        'severity': SEVERITY_WORDS.get(sev_text.split()[0] if sev_text else '', ''),
        'exploited': exploited,
        'status': 'withdrawn' if category in ('csaf_withdrawn', 'csaf_superseded') else 'published',
        'revision': P.text(tracking.get('version'), 40),
        'published_at': P.iso(tracking.get('initial_release_date')),
        'modified_at': P.iso(tracking.get('current_release_date')),
        'references': P.http_urls(refs),
        'affected': affected,
    }
    if exploited:
        payload['exploitation_status'] = 'active'
    if patch_available:
        payload['patch_available'] = True
    if best:
        payload['cvss_score'], payload['cvss_version'], payload['cvss_vector'] = best
    raw_ref = doc_url if doc_url.startswith('https://') else ''
    return FeedRecord('advisory', tid, payload, raw_ref=raw_ref)


def _affected(products, affected_ids, fixed_ids, category, vendor_hint):
    groups = {}

    def group(info):
        vendor = info.get('vendor') or vendor_hint
        product = info.get('product') or info.get('name') or ''
        key = (vendor.lower(), product.lower(), info.get('platform', '').lower())
        g = groups.get(key)
        if g is None:
            g = groups[key] = {'vendor': vendor[:200], 'product': product[:300], 'cpe': info.get('cpe', ''),
                               'purl': _base_purl(info.get('purl', '')), 'version_ranges': [],
                               'fixed_versions': [], 'components': [], 'configurations': [],
                               'platform': info.get('platform', '')[:120], '_affected': False}
        comp = info.get('component')
        if comp and comp not in g['components'] and len(g['components']) < 50:
            g['components'].append(comp[:200])
        return g

    for pid in dict.fromkeys(affected_ids):
        info = products.get(pid) or {'name': pid}
        g = group(info)
        g['_affected'] = True
        version = info.get('version') or _purl_version(info.get('purl', ''))
        scheme = P.scheme_for(purl=info.get('purl', ''), version=version or info.get('version_range', ''),
                              vendor=g['vendor'])
        if info.get('version_range'):
            g['version_ranges'].extend(P.constraint_ranges(info['version_range'], scheme))
        elif version:
            g['version_ranges'].append({'scheme': scheme, 'introduced': version, 'last_affected': version})
    for pid in dict.fromkeys(fixed_ids):
        info = products.get(pid) or {'name': pid}
        g = group(info)
        version = info.get('version') or _purl_version(info.get('purl', ''))
        if version and version not in g['fixed_versions'] and len(g['fixed_versions']) < 50:
            g['fixed_versions'].append(version)
    out = []
    for g in groups.values():
        was_affected = g.pop('_affected')
        if not was_affected:
            # A vendor advisory that only lists fixed packages: versions below a single fixed
            # version of that stream are affected. Several fixed versions stay a fixed list.
            if category != 'csaf_security_advisory' or not g['fixed_versions']:
                continue
            if len(g['fixed_versions']) == 1:
                fv = g['fixed_versions'][0]
                g['version_ranges'] = [{'scheme': P.scheme_for(purl=g['purl'], version=fv, vendor=g['vendor']),
                                        'introduced': '0', 'fixed': fv}]
        g['version_ranges'] = g['version_ranges'][:50]
        if g['product']:
            out.append(g)
        if len(out) >= 500:
            break
    return out


def parse_checksum(body):
    """The hex digest of a `.sha256` / `.sha512` file ("<hex>  <file name>")."""
    try:
        text = (body or b'').decode('ascii')
    except UnicodeDecodeError:
        raise P.ParseError('checksum file is not ASCII') from None
    m = HASH_RE.match(text)
    if not m:
        raise P.ParseError('checksum file unreadable')
    return m.group(1)


# --- discovery and fetching -------------------------------------------------------------------------------------

class CsafConnector(FeedConnector):
    """A CSAF provider, discovered from its provider-metadata.json."""
    kinds = ('vendor', 'cert', 'custom')
    supplies = ('advisory',)
    default_interval_minutes = 360
    vendor_hint = ''

    def __init__(self, key='csaf', label='CSAF provider', vendor_hint=''):
        self.key = key
        self.label = label
        self.vendor_hint = vendor_hint

    def rate_wait(self, source):
        rate = getattr(source, 'rate_limit_per_minute', None) or 30
        return min(60.0 / rate * 1.5, 30.0)

    def _same_host(self, source, url):
        try:
            parts = urlsplit(url)
        except ValueError:
            return False
        return parts.scheme == 'https' and (parts.hostname or '').lower() in self.allowed_hosts(source)

    def distributions(self, source, metadata):
        """([directory URLs], [ROLIE feed URLs], [skipped notes]) on the
        source's own host."""
        md = P.as_dict(metadata)
        if not md or not isinstance(md.get('distributions'), list):
            raise P.ParseError('provider metadata has no distributions')
        dirs, feeds, skipped = [], [], []
        for d in P.as_list(md.get('distributions'), 50):
            d = P.as_dict(d)
            url = P.text(d.get('directory_url'), 500)
            if url:
                if not url.endswith('/'):
                    url += '/'
                (dirs if self._same_host(source, url) else skipped).append(url)
            for f in P.as_list(P.dget(d, 'rolie', 'feeds'), 50):
                f = P.as_dict(f)
                if P.text(f.get('tlp_label'), 20).upper() not in PUBLIC_TLP:
                    continue
                furl = P.text(f.get('url'), 500)
                if furl:
                    (feeds if self._same_host(source, furl) else skipped).append(furl)
        return dirs, feeds, skipped

    def _changes(self, source, directory, wait):
        body, _res = self.get_bytes(source, urljoin(directory, 'changes.csv'), max_bytes=INDEX_MAX_BYTES,
                                    conditional=False, rate_wait=wait)
        rows = []
        try:
            reader = csv.reader(io.StringIO((body or b'').decode('utf-8-sig', 'replace')))
            for n, row in enumerate(reader):
                if n > 500000:
                    break
                if len(row) < 2:
                    continue
                path, ts = row[0].strip(), utc_key(row[1])
                url = self._doc_url(directory, path)
                if url and ts:
                    rows.append((ts, path, url))
        except csv.Error as exc:
            raise P.ParseError(f'changes.csv unreadable: {exc}') from None
        return rows

    def _doc_url(self, directory, path):
        if not path or len(path) > 300 or not path.endswith('.json') or '\\' in path or '://' in path \
                or path.startswith('/'):
            return ''
        norm = posixpath.normpath(path)
        if norm.startswith('..'):
            return ''
        return urljoin(directory, norm)

    def _rolie(self, source, feed_url, wait, hash_links=None):
        data, _res = self.get_json(source, feed_url, max_bytes=INDEX_MAX_BYTES, conditional=False, rate_wait=wait)
        rows = []
        for e in P.as_list(P.dget(data, 'feed', 'entry'), 500000):
            e = P.as_dict(e)
            url = P.text(P.dget(e, 'content', 'src'), 500)
            links = [P.as_dict(link) for link in P.as_list(e.get('link'), 20)]
            if not url:
                url = next((P.text(link.get('href'), 500) for link in links if link.get('rel') == 'self'), '')
            ts = utc_key(e.get('updated') or e.get('published'))
            if url and ts and url.endswith('.json') and self._same_host(source, url):
                rows.append((ts, url, url))
                if hash_links is not None:
                    hashes = [P.text(link.get('href'), 500) for link in links if link.get('rel') == 'hash']
                    hashes = [h for h in hashes if h and self._same_host(source, h)
                              and h.lower().endswith(('.sha256', '.sha512'))]
                    if hashes:
                        hash_links[url] = hashes
        return rows

    def _checksum(self, source, url, wait):
        """(algorithm, hex digest) the provider publishes for `url`, or
        (None, None) when it publishes none (404). Raises ParseError on an
        unreadable checksum file."""
        for ext in ('.sha256', '.sha512'):
            try:
                body, _r = self.get_bytes(source, url + ext, max_bytes=HASH_MAX_BYTES, conditional=False,
                                          rate_wait=wait, allowed_types=HASH_TYPES)
            except safe_http.DownloadError as exc:
                if getattr(exc, 'status_code', None) in (403, 404, 410):
                    continue
                raise
            return ext[1:], parse_checksum(body)
        return None, None

    def _verify(self, source, url, body, hash_urls, wait):
        """'verified' or 'unverified' (nothing published); ParseError on a mismatch."""
        if hash_urls:
            href = hash_urls[0]
            body_h, _r = self.get_bytes(source, href, max_bytes=HASH_MAX_BYTES, conditional=False,
                                        rate_wait=wait, allowed_types=HASH_TYPES)
            algo, digest = ('sha512' if href.lower().endswith('.sha512') else 'sha256'), parse_checksum(body_h)
        else:
            algo, digest = self._checksum(source, url, wait)
        if algo is None:
            return 'unverified'
        actual = hashlib.new(algo, body).hexdigest()
        if not hmac.compare_digest(actual, digest.lower()):
            raise P.ParseError(f'{algo} checksum mismatch: the document was not stored')
        return 'verified'

    def fetch(self, source, checkpoint):
        cp = dict(checkpoint or {})
        result = FetchResult(checkpoint=cp)
        wait = self.rate_wait(source)
        metadata, res = self.get_json(source, source.url, max_bytes=2 * 1024 * 1024, conditional=False,
                                      rate_wait=wait)
        result.http_status = res.status_code
        dirs, feeds, skipped = self.distributions(source, metadata)
        hash_links = {}
        integrity = {'verified': 0, 'unverified': 0, 'rejected': 0}
        if skipped:
            result.errors.append(f'{len(skipped)} distribution(s) on another host were not followed.')
        since_map = dict(cp.get('since') or {})
        floor = (datetime.now(dt_timezone.utc) - timedelta(days=INITIAL_WINDOW_DAYS)).strftime('%Y-%m-%dT%H:%M:%SZ')
        pending = []   # (ts, path, url, distribution)
        for dist in dirs + feeds:
            try:
                rows = (self._changes(source, dist, wait) if dist in dirs
                        else self._rolie(source, dist, wait, hash_links))
            except P.ParseError as exc:
                result.errors.append(f'{urlsplit(dist).path}: {exc}')
                continue
            mark = since_map.get(dist)
            for ts, path, url in rows:
                if mark and (ts, path) <= tuple(mark):
                    continue
                if not mark and ts < floor:
                    continue
                pending.append((ts, path, url, dist))
        pending.sort()
        budget = int(cp.get('max_documents') or MAX_DOCUMENTS_PER_RUN)
        for ts, path, url, dist in pending[:budget]:
            try:
                body, _r = self.get_bytes(source, url, max_bytes=DOCUMENT_MAX_BYTES, conditional=False,
                                          rate_wait=wait, allowed_types=JSON_TYPES)
                try:
                    state = self._verify(source, url, body, hash_links.get(url), wait)
                except P.ParseError:
                    integrity['rejected'] += 1
                    raise
                integrity[state] += 1
                rec = parse_document(P.load_json(body, max_bytes=DOCUMENT_MAX_BYTES), doc_url=url,
                                     vendor_hint=self.vendor_hint)
            except (P.ParseError, safe_http.DownloadError) as exc:
                if isinstance(exc, safe_http.RateLimitedError):
                    break   # keep the checkpoint at the last document read; the rest waits for the next run
                result.failed += 1
                if len(result.errors) < 20:
                    result.errors.append(f'{posixpath.basename(path)[:80]}: {exc}')
                since_map[dist] = [ts, path]
                continue
            if rec is not None:
                result.records.append(rec)
            since_map[dist] = [ts, path]
        if len(pending) > budget:
            result.errors.append(f'{len(pending) - budget} more document(s) wait for the next run.')
        cp['since'] = since_map
        cp['integrity'] = integrity   # the last run's checksum results
        if integrity['rejected']:
            result.errors.append(f'{integrity["rejected"]} document(s) failed the checksum check.')
        return result
