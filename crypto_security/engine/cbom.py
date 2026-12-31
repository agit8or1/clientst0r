"""CycloneDX JSON reader (158): declared content only, no network, no keys.

    read(data: bytes) -> Bom

References inside the document (schema, urls, serial numbers) are never
followed. `value` of related crypto material can hold a key: such a component
is counted, and its value is neither returned nor quoted in an error.
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field

VERSIONS = ('1.4', '1.5', '1.6', '1.7')
MAX_BYTES = 10 * 1024 * 1024
MAX_DEPTH = 40
MAX_COMPONENTS = 20000
MAX_TEXT = 300
_FUNCTIONS = {'sign': 'signature', 'verify': 'signature', 'keygen': '', 'encapsulate': 'key_establishment',
              'decapsulate': 'key_establishment', 'keyderive': 'kdf', 'digest': 'hash', 'tag': 'mac',
              'encrypt': 'bulk_encryption', 'decrypt': 'bulk_encryption'}
_PRIMITIVES = {'signature': 'signature', 'hash': 'hash', 'mac': 'mac', 'kdf': 'kdf', 'kem': 'key_establishment',
               'key-agree': 'key_establishment', 'ae': 'bulk_encryption', 'block-cipher': 'bulk_encryption',
               'stream-cipher': 'bulk_encryption'}


class BomRefused(ValueError):
    """The file can't be read; the message is safe to show."""


@dataclass(frozen=True)
class BomComponent:
    ref: str
    name: str
    version: str = ''
    vendor: str = ''
    kind: str = 'component'        # component, algorithm, certificate, protocol
    purpose: str = 'unknown'
    algorithm: str = ''
    protocol: str = ''
    protocol_version: str = ''
    not_after: str = ''


@dataclass
class Bom:
    spec_version: str
    components: list = field(default_factory=list)
    dependencies: dict = field(default_factory=dict)
    key_material_skipped: int = 0
    warnings: list = field(default_factory=list)


def _text(value):
    return str(value).strip()[:MAX_TEXT] if isinstance(value, (str, int, float)) and value is not True else ''


def _dict(value):
    return value if isinstance(value, dict) else {}


def _list(value):
    return value if isinstance(value, list) else []


def _depth_ok(value):
    level = [value]
    for _ in range(MAX_DEPTH):
        level = [child for item in level if isinstance(item, (dict, list))
                 for child in (item.values() if isinstance(item, dict) else item)]
        if not level:
            return True
    return False


def _no_constant(_name):
    raise ValueError('not a number')


def _load(data):
    if len(data) > MAX_BYTES:
        raise BomRefused(f'The file is larger than {MAX_BYTES // (1024 * 1024)} MB.')
    try:
        document = json.loads(data.decode('utf-8-sig'), parse_constant=_no_constant)
    except (ValueError, RecursionError):
        raise BomRefused('This is not a valid JSON file.') from None
    if not isinstance(document, dict) or document.get('bomFormat') != 'CycloneDX':
        raise BomRefused('This is not a CycloneDX file in JSON format.')
    if document.get('specVersion') not in VERSIONS:
        raise BomRefused('This CycloneDX version is not supported. Supported: ' + ', '.join(VERSIONS) + '.')
    if not _depth_ok(document):
        raise BomRefused('The file is nested too deeply.')
    return document


def _purpose(properties):
    found = {_FUNCTIONS.get(_text(f).lower(), '') for f in _list(properties.get('cryptoFunctions'))} - {''}
    if len(found) == 1:
        return found.pop()
    return _PRIMITIVES.get(_text(properties.get('primitive')).lower(), 'unknown')


def _crypto(base, properties):
    kind = _text(properties.get('assetType'))
    if kind == 'algorithm':
        details = _dict(properties.get('algorithmProperties'))
        return BomComponent(**base, kind=kind, algorithm=base['name'], purpose=_purpose(details))
    if kind == 'certificate':
        details = _dict(properties.get('certificateProperties'))
        return BomComponent(**base, kind=kind, purpose='certificate', not_after=_text(details.get('notValidAfter')))
    if kind == 'protocol':
        details = _dict(properties.get('protocolProperties'))
        return BomComponent(**base, kind=kind, protocol=_text(details.get('type')),
                            protocol_version=_text(details.get('version')))
    return None


def _flatten(components):
    stack, count = list(reversed(_list(components))), 0
    while stack:
        item = stack.pop()
        count += 1
        if count > MAX_COMPONENTS:
            raise BomRefused(f'The file has more than {MAX_COMPONENTS} components.')
        if isinstance(item, dict):
            yield item
            stack.extend(reversed(_list(item.get('components'))))


def read(data: bytes) -> Bom:
    document = _load(data)
    bom, seen = Bom(document['specVersion']), set()
    for item in _flatten(document.get('components')):
        base = {'ref': _text(item.get('bom-ref')), 'name': _text(item.get('name')),
                'version': _text(item.get('version')),
                'vendor': _text(_dict(item.get('supplier')).get('name')) or _text(item.get('publisher'))}
        properties = _dict(item.get('cryptoProperties'))
        if _text(properties.get('assetType')) == 'related-crypto-material':
            bom.key_material_skipped += 1
            continue
        if not base['name']:
            bom.warnings.append('A component without a name was skipped.')
            continue
        if base['ref'] and base['ref'] in seen:
            raise BomRefused('Two components use the same reference.')
        seen.add(base['ref'])
        component = _crypto(base, properties) if properties else BomComponent(**base)
        if component is None:
            bom.warnings.append('A cryptographic component of an unknown kind was skipped.')
        else:
            bom.components.append(component)
    bom.dependencies.update(_dependencies(document, seen))
    return bom


def _dependencies(document, known):
    found = {}
    for row in _list(document.get('dependencies')):
        ref = _text(_dict(row).get('ref'))
        if ref in known:
            found[ref] = [t for t in map(_text, _list(row.get('dependsOn'))) if t in known]
    return found
