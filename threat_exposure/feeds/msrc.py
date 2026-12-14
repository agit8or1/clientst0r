"""Microsoft Security Response Center (119.7).

Two parts, one source (`msrc`):

* **Advisories**: Microsoft's CSAF provider
  (`https://msrc.microsoft.com/csaf/provider-metadata.json`), read by the
  shared CSAF connector (feeds.csaf): CVEs, products and fixed builds
  (`product_version_range`), KB articles as vendor fixes, exploitation
  ("Exploited:Yes"), CVSS.
* **Update supersedence**: the CVRF v3 monthly documents
  (`https://api.msrc.microsoft.com/cvrf/v3.0/updates`, JSON). Each vendor-fix
  remediation names its KB (`Description.Value`) and the KB it supersedes
  (`Supercedence`); these become `supersedence` records for the 119.3
  catalog (PatchSupersedence, origin feed), so an installed newer cumulative
  update counts as the older fix. At most `CVRF_DOCS_PER_RUN` monthly
  documents per run, oldest change first; a first run reads the last
  `CVRF_INITIAL_MONTHS`. A CVRF failure is recorded and never discards the
  advisories of the same run. Set `checkpoint['cvrf'] = false` to skip it.
"""
from __future__ import annotations

import re
from urllib.parse import urlsplit

from core import safe_http

from . import advisory_parse as P
from .base import FeedRecord
from .csaf import CsafConnector, utc_key

CVRF_HOST = 'api.msrc.microsoft.com'
CVRF_UPDATES_URL = f'https://{CVRF_HOST}/cvrf/v3.0/updates'
CVRF_DOCS_PER_RUN = 2
CVRF_INITIAL_MONTHS = 3
CVRF_MAX_BYTES = 96 * 1024 * 1024
MAX_SUPERSEDENCE = 20000
_KB_RE = re.compile(r'^(?:KB)?(\d{5,8})$', re.I)


def supersedence_records(doc):
    """CVRF JSON document -> [supersedence FeedRecord] (one per KB and
    product)."""
    doc = P.as_dict(doc)
    names = {}
    for p in P.as_list(P.dget(doc, 'ProductTree', 'FullProductName'), 50000):
        p = P.as_dict(p)
        pid = P.text(p.get('ProductID'), 40)
        if pid:
            names[pid] = P.text(p.get('Value'), 200)
    seen, out = set(), []
    for vuln in P.as_list(doc.get('Vulnerability'), 5000):
        for rem in P.as_list(P.as_dict(vuln).get('Remediations'), 2000):
            rem = P.as_dict(rem)
            kb = _KB_RE.match(P.text(P.dget(rem, 'Description', 'Value'), 20))
            sup = P.text(rem.get('Supercedence'), 200)
            if not kb or not sup:
                continue
            olds = [f'KB{m.group(1)}' for m in (_KB_RE.match(x.strip()) for x in re.split(r'[,;\s]+', sup)) if m]
            olds = [o for o in olds if o != f'KB{kb.group(1)}']
            if not olds:
                continue
            for pid in P.as_list(rem.get('ProductID'), 500) or ['']:
                product = names.get(P.text(pid, 40), '')
                key = (kb.group(1), tuple(olds), product)
                if key in seen:
                    continue
                seen.add(key)
                out.append(FeedRecord('supersedence', f'KB{kb.group(1)}@{P.text(pid, 40) or "-"}'[:200],
                                      {'update_id': f'KB{kb.group(1)}', 'supersedes': olds, 'product': product,
                                       'note': 'MSRC CVRF'}))
                if len(out) >= MAX_SUPERSEDENCE:
                    return out
    return out


class MsrcConnector(CsafConnector):
    kinds = ('vendor', 'custom')
    supplies = ('advisory', 'supersedence')
    extra_hosts = (CVRF_HOST,)

    def __init__(self):
        super().__init__(key='msrc', label='Microsoft Security Response Center', vendor_hint='Microsoft')

    def _cvrf(self, source, cp, result):
        wait = self.rate_wait(source)
        data, _res = self.get_json(source, CVRF_UPDATES_URL, conditional=False, rate_wait=wait,
                                   headers={'Accept': 'application/json'})
        docs = []
        for u in P.as_list(P.as_dict(data).get('value'), 1000):
            u = P.as_dict(u)
            url = P.text(u.get('CvrfUrl'), 300)
            ts = utc_key(u.get('CurrentReleaseDate'))
            parts = urlsplit(url)
            if ts and parts.scheme == 'https' and parts.hostname == CVRF_HOST:
                docs.append((ts, url))
        docs.sort()
        since = P.text(cp.get('cvrf_since'), 40)
        todo = [d for d in docs if d[0] > since] if since else docs[-CVRF_INITIAL_MONTHS:]
        for ts, url in todo[:CVRF_DOCS_PER_RUN]:
            doc, _r = self.get_json(source, url, conditional=False, rate_wait=wait, max_bytes=CVRF_MAX_BYTES,
                                    headers={'Accept': 'application/json'})
            result.records.extend(supersedence_records(doc))
            cp['cvrf_since'] = ts

    def fetch(self, source, checkpoint):
        result = super().fetch(source, checkpoint)
        cp = result.checkpoint
        if cp.get('cvrf', True) is not False:
            try:
                self._cvrf(source, cp, result)
            except (P.ParseError, safe_http.DownloadError, safe_http.UnsafeURLError) as exc:
                result.errors.append(f'CVRF supersedence: {exc}')
        return result
