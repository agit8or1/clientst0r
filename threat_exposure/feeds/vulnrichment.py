"""CISA Vulnrichment (119.6, SOURCES.md row 5; CC0-1.0).

CISA publishes its enrichment (SSVC decision points, KEV reference, CVSS and
CWE where the CNA gave none) as the "CISA ADP Vulnrichment" container of
each CVE record. The same files sit in github.com/cisagov/vulnrichment and
in the CVE List, so this connector reads the CVE List delta log and record
files (feeds.cvelist: same queue, checkpoint and mirror handling; one sync
instead of two) and keeps only the CISA ADP container:

* SSVC "Exploitation" (none / poc / active) -> exploitation status;
* the ADP's CVSS (only used when no catalog gave one: intel.merge ranks the
  CNA / NVD value first);
* a KEV entry -> known exploited with its date added.

Each becomes a `threat_signal`: it enriches a CVE that another source
describes and never creates a threat by itself, except when it states a
KEV listing (the store's rule). Records without a CISA ADP container are
skipped, not counted as failures. SSVC "Automatable" (yes / no) and
"Technical Impact" (partial / total) and the ADP's CWE ids are kept as the
advisory's signals and merged onto the threat (119.6).
"""
from __future__ import annotations

from .advisory_parse import cve5_cwes
from .base import FeedRecord
from .cvelist import CveListConnector, _cvss, _text, record_path
from .kev import _cve

ADP_NAMES = ('cisa-adp',)
BLOB_URL = 'https://github.com/cisagov/vulnrichment/blob/develop/'
EXPLOITATION = {'none': 'none', 'poc': 'poc', 'active': 'active'}


def cisa_adp(doc):
    for adp in ((doc or {}).get('containers') or {}).get('adp') or ():
        name = str((adp.get('providerMetadata') or {}).get('shortName') or '').lower()
        if name in ADP_NAMES or str(adp.get('title') or '').lower() == 'cisa adp vulnrichment':
            return adp
    return None


def normalize_adp(item):
    cve_id = _cve(item.get('cve'))
    adp = item.get('adp') or {}
    if not cve_id:
        raise ValueError('Vulnrichment record without a valid CVE id')
    payload = {'cve': cve_id, 'ssvc': {}}
    for m in adp.get('metrics') or ():
        other = m.get('other') if isinstance(m, dict) else None
        if not isinstance(other, dict):
            continue
        content = other.get('content') or {}
        if other.get('type') == 'ssvc':
            for opt in content.get('options') or ():
                if isinstance(opt, dict):
                    for k, v in opt.items():
                        payload['ssvc'][_text(k, 40)] = _text(v, 40).lower()
        elif other.get('type') == 'kev' and content.get('dateAdded'):
            payload.update({'kev_listed': True, 'kev_date_added': content.get('dateAdded'), 'exploited': True})
    ssvc = {k.lower(): v for k, v in payload['ssvc'].items()}
    if ssvc.get('automatable') in ('yes', 'no'):
        payload['ssvc_automatable'] = ssvc['automatable']
    if ssvc.get('technical impact') in ('partial', 'total'):
        payload['ssvc_technical_impact'] = ssvc['technical impact']
    cwes = cve5_cwes(adp)
    if cwes:
        payload['cwe_ids'] = cwes
    exploitation = EXPLOITATION.get(payload['ssvc'].get('Exploitation', ''))
    if exploitation:
        payload['exploitation_status'] = exploitation
    score, version, vector, severity = _cvss(adp.get('metrics'))
    if score is not None:
        payload.update({'cvss_score': score, 'cvss_version': version, 'cvss_vector': vector})
        if severity in ('critical', 'high', 'medium', 'low'):
            payload['severity'] = severity
    path = record_path(cve_id).split('/', 1)[1]     # <year>/<n>xxx/<id>.json
    return FeedRecord('threat_signal', cve_id, payload, BLOB_URL + path)


class VulnrichmentConnector(CveListConnector):
    key = 'vulnrichment'
    label = 'CISA Vulnrichment'
    kinds = ('vuln_catalog',)
    default_interval_minutes = 1440
    supplies = ('threat_signal',)
    custom_ok = False

    def extract(self, doc):
        adp = cisa_adp(doc)
        if adp is None:
            return None
        return {'cve': ((doc or {}).get('cveMetadata') or {}).get('cveId'), 'adp': adp}

    def normalize(self, raw):
        if isinstance(raw, dict) and '_error' in raw:
            raise ValueError(raw['_error'])
        return normalize_adp(raw)


CONNECTOR = VulnrichmentConnector()
