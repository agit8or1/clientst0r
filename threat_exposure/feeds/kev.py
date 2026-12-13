"""CISA Known Exploited Vulnerabilities (119.6, SOURCES.md row 1).

One JSON file (CC0 1.0; no endorsement implied) with every listed CVE. There
is no delta API, so each run:

* asks with the stored ETag / Last-Modified (an unchanged catalog answers
  304 and costs nothing);
* skips the parse when `catalogVersion` equals the stored one;
* turns every entry into a `threat_signal` (known exploited, date added,
  due date, ransomware use, required action) for intel.store.ingest. A KEV
  listing raises the known-exploited flag, so the store creates the CVE's
  threat when no other source described it yet;
* emits "no longer listed" (kev_listed False, status published: the CVE is
  not withdrawn, only delisted) for a CVE that left the catalog since the
  previous run. Only the KEV source can lower its own flag (intel.merge).

Signals carry no vendor / product text, so a KEV row never matches customer
inventory by itself; products come from the NVD / CVE List / vendor records
of the same threat.
"""
from __future__ import annotations

import re

from core import safe_http

from .. import http
from ..sources.connector import FeedConnector, Page
from .base import FeedRecord

CVE_RE = re.compile(r'^CVE-\d{4}-\d{4,}$')
CATALOG_PAGE = 'https://www.cisa.gov/known-exploited-vulnerabilities-catalog?field_cve='
MAX_ENTRIES = 50000


def _cve(value):
    cve = str(value or '').strip().upper()
    return cve if CVE_RE.match(cve) else ''


class KevConnector(FeedConnector):
    key = 'cisa_kev'
    label = 'CISA Known Exploited Vulnerabilities'
    kinds = ('exploitation',)
    default_interval_minutes = 360
    supplies = ('threat_signal',)
    max_pages = 1
    custom_ok = True        # a self-hosted mirror of the same JSON file

    def fetch_page(self, source, checkpoint, cursor):
        data, res = self.get_json(source, source.url, max_bytes=30 * 1024 * 1024)
        cp = http.remember_validators(checkpoint, source.url, res)
        if data is None:
            return Page(not_modified=True, http_status=res.status_code or 304)
        if not isinstance(data, dict) or not isinstance(data.get('vulnerabilities'), list):
            raise safe_http.DownloadError('The KEV catalog has no "vulnerabilities" list',
                                          health_reason='invalid_response')
        version = str(data.get('catalogVersion') or '')[:40]
        if version and version == checkpoint.get('catalog_version'):
            return Page(records=[], checkpoint=cp, http_status=res.status_code)
        entries = data['vulnerabilities'][:MAX_ENTRIES]
        listed = []
        for entry in entries:
            cve = _cve(entry.get('cveID')) if isinstance(entry, dict) else ''
            if cve:
                listed.append(cve)
        previous = set(checkpoint.get('listed') or ())
        delisted = sorted(previous - set(listed))
        records = list(entries) + [{'_delisted': cve} for cve in delisted]
        cp.update({'catalog_version': version, 'date_released': str(data.get('dateReleased') or '')[:40],
                   'count': len(listed), 'listed': sorted(set(listed))})
        return Page(records=records, checkpoint=cp, http_status=res.status_code)

    def normalize(self, raw):
        if not isinstance(raw, dict):
            return None
        if '_delisted' in raw:
            cve = raw['_delisted']
            return FeedRecord('threat_signal', cve, {'cve': cve, 'kev_listed': False}, CATALOG_PAGE + cve)
        cve = _cve(raw.get('cveID'))
        if not cve:
            raise ValueError('KEV entry without a valid cveID')
        ransomware = str(raw.get('knownRansomwareCampaignUse') or '').strip().lower()
        payload = {
            'cve': cve,
            'title': str(raw.get('vulnerabilityName') or '')[:300],
            'description': str(raw.get('shortDescription') or ''),
            'remediation': str(raw.get('requiredAction') or ''),
            'kev_listed': True,
            'kev_date_added': raw.get('dateAdded') or None,
            'kev_due_date': raw.get('dueDate') or None,
            'kev_ransomware': ransomware if ransomware in ('known', 'unknown') else '',
            'exploited': True,
            'exploitation_status': 'active',
        }
        return FeedRecord('threat_signal', cve, payload, CATALOG_PAGE + cve)


CONNECTOR = KevConnector()
