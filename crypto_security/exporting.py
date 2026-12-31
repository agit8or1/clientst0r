"""Inventory exports (158): a table, and a CycloneDX 1.6 CBOM. Exports carry
names, algorithms and evidence dates; the module holds no key material."""
from __future__ import annotations

import uuid

from core.csv_safe import iter_rows

from .models import CryptoRecord

LIMIT = 20000
HEADERS = ('asset', 'category', 'component', 'component_version', 'vendor', 'protocol', 'protocol_version',
           'algorithm', 'purpose', 'state', 'confidence', 'observed_at', 'source', 'evidence_valid_until', 'conflicting')
PRIMITIVES = {'signature': 'signature', 'hash': 'hash', 'mac': 'mac', 'kdf': 'kdf', 'key_establishment': 'key-agree',
              'bulk_encryption': 'ae', 'storage_encryption': 'ae', 'password_storage': 'kdf'}


def records(organization):
    return CryptoRecord.objects.filter(organization=organization, retired_at=None).select_related(
        'current').order_by('pk')


def table_rows(organization):
    yield HEADERS
    for r in iter_rows(records(organization), LIMIT):
        e = r.current
        yield (r.asset_name, r.category, r.component, r.component_version, r.vendor, r.protocol, r.protocol_version,
               r.algorithm_name, r.purpose, e.state if e else '', e.confidence if e else '',
               e.last_seen_at.isoformat() if e else '', e.source if e else '',
               e.fresh_until.isoformat() if e else '', 'yes' if r.conflicting else 'no')


def _component(record):
    primitive = PRIMITIVES.get(record.purpose, 'unknown')
    if primitive == 'key-agree' and 'kem' in record.algorithm_key.lower():
        primitive = 'kem'
    properties = {'primitive': primitive}
    if record.parameter:
        properties['parameterSetIdentifier'] = record.parameter
    seen = record.current
    notes = [('clientst0r:asset', record.asset_name), ('clientst0r:component', record.component),
             ('clientst0r:category', record.category), ('clientst0r:state', seen.state if seen else 'unknown'),
             ('clientst0r:confidence', seen.confidence if seen else 'unknown')]
    return {'type': 'cryptographic-asset', 'bom-ref': f'crypto-{record.pk}', 'name': record.algorithm_name,
            'cryptoProperties': {'assetType': 'algorithm', 'algorithmProperties': properties},
            'properties': [{'name': k, 'value': v} for k, v in notes if v]}


def cbom(organization, now):
    return {'bomFormat': 'CycloneDX', 'specVersion': '1.6', 'serialNumber': f'urn:uuid:{uuid.uuid4()}', 'version': 1,
            'metadata': {'timestamp': now.isoformat(), 'component': {
                'type': 'application', 'bom-ref': 'customer', 'name': organization.name}},
            'components': [_component(r) for r in iter_rows(records(organization), LIMIT)]}


__all__ = ['HEADERS', 'cbom', 'table_rows']
