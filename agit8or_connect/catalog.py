"""Agit8or application catalog: validation, release manifests, signature verification and change review.

The catalog (``catalog/`` at the repository root, docs/catalog/CATALOG.md) is PUBLIC, DESCRIPTIVE data: which
applications exist, what each advertises, which integration profiles they take part in. Everything here treats
it as untrusted input:

- Nothing in a catalog grants a scope, approves a connection, adds an approved address, changes a connection or
  enables remote execution. A host reads it to label screens and to pre-fill wizards; every decision still goes
  through the protocol (discovery, pairing, both administrators' approval).
- No code is ever loaded from a catalog. Icons are monograms (text + colour) rendered by the host; no HTML, SVG or
  remote images are referenced.
- Hosts never fetch the catalog at run time. They ship a bundled release, verify it against a pinned manifest
  hash or a release signature, keep the last known good release, and upgrade or roll back only on an explicit
  administrator action.

Release format: ``manifest.json`` lists every catalog file with its SHA-256 and the catalog version;
``manifest.sig.json`` is an Ed25519 signature over the canonical JSON of the manifest by a release key. Trusted
release keys are configured by the HOST (or pinned in its code), never taken from the catalog itself.
"""
from __future__ import annotations

import json
import os
import re
from typing import Any, Dict, Iterable, List, Mapping, Optional, Sequence, Tuple

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey, Ed25519PublicKey

from .canonical import b64url, canonical_bytes, from_b64url, sha256_hex
from .keys import raw_public, thumbprint

MANIFEST = 'manifest.json'
SIGNATURE = 'manifest.sig.json'
MANIFEST_SCHEMA = 'agit8or-catalog/manifest/1'
SIGNATURE_SCHEMA = 'agit8or-catalog/signature/1'
STATUSES = ('available', 'preview', 'planned', 'deprecated', 'unsupported')
# Ordered weakest -> strongest claim; moving right is a capability expansion that needs review.
_STATUS_RANK = {'unsupported': 0, 'deprecated': 1, 'planned': 2, 'preview': 3, 'available': 4}
MAX_FILE_BYTES = 256 * 1024
_SAFE_PATH = re.compile(r'^[a-z0-9][A-Za-z0-9._/-]{0,200}\.json$')


class CatalogError(Exception):
    """A catalog that must not be used. `code` is stable; `message` is for administrators."""

    def __init__(self, code: str, message: str):
        super().__init__(f'{code}: {message}')
        self.code, self.message = code, message


# --- schema validation (the subset the repository's schemas use; no dependency) --------------------------

_TYPES = {
    'object': lambda v: isinstance(v, dict), 'array': lambda v: isinstance(v, list),
    'string': lambda v: isinstance(v, str), 'boolean': lambda v: isinstance(v, bool),
    'integer': lambda v: isinstance(v, int) and not isinstance(v, bool),
    'number': lambda v: isinstance(v, (int, float)) and not isinstance(v, bool), 'null': lambda v: v is None,
}


def schema_errors(schema: Mapping, value: Any, schemas: Mapping[str, Mapping], path: str = '$') -> List[str]:
    """Errors of `value` against `schema`. Supports $ref (to a schema name in `schemas`), type, const, enum,
    pattern, min/maxLength, minimum/maximum, items, min/maxItems, uniqueItems, required, properties,
    additionalProperties, maxProperties and anyOf. Unknown keywords are refused so a schema cannot silently
    rely on an unchecked rule."""
    known = {'$schema', '$id', '$ref', 'title', 'description', 'type', 'const', 'enum', 'pattern', 'minLength',
             'maxLength', 'minimum', 'maximum', 'items', 'minItems', 'maxItems', 'uniqueItems', 'required',
             'properties', 'additionalProperties', 'maxProperties', 'anyOf', 'examples', 'x-note'}
    unknown = set(schema) - known
    if unknown:
        return [f'{path}: schema uses unsupported keyword(s) {sorted(unknown)}']
    errs: List[str] = []
    if '$ref' in schema:
        ref = schema['$ref']
        if ref not in schemas:
            return [f'{path}: unknown schema reference {ref!r}']
        errs += schema_errors(schemas[ref], value, schemas, path)
    if 'anyOf' in schema:
        if not any(not schema_errors(s, value, schemas, path) for s in schema['anyOf']):
            errs.append(f'{path}: matches none of anyOf')
    t = schema.get('type')
    if t is not None:
        ts = t if isinstance(t, list) else [t]
        if not any(_TYPES[x](value) for x in ts):
            return errs + [f'{path}: expected {t}']
    if 'const' in schema and value != schema['const']:
        errs.append(f'{path}: expected {schema["const"]!r}')
    if 'enum' in schema and value not in schema['enum']:
        errs.append(f'{path}: {value!r} not in {schema["enum"]}')
    if isinstance(value, str):
        if 'pattern' in schema and not re.search(schema['pattern'], value):
            errs.append(f'{path}: does not match {schema["pattern"]}')
        if len(value) < schema.get('minLength', 0) or len(value) > schema.get('maxLength', 1 << 30):
            errs.append(f'{path}: length {len(value)} out of range')
    if _TYPES['number'](value):
        if 'minimum' in schema and value < schema['minimum']:
            errs.append(f'{path}: below {schema["minimum"]}')
        if 'maximum' in schema and value > schema['maximum']:
            errs.append(f'{path}: above {schema["maximum"]}')
    if isinstance(value, list):
        if len(value) < schema.get('minItems', 0) or len(value) > schema.get('maxItems', 1 << 30):
            errs.append(f'{path}: {len(value)} items out of range')
        if schema.get('uniqueItems') and len({json.dumps(v, sort_keys=True) for v in value}) != len(value):
            errs.append(f'{path}: items not unique')
        if 'items' in schema:
            for i, v in enumerate(value):
                errs += schema_errors(schema['items'], v, schemas, f'{path}[{i}]')
    if isinstance(value, dict):
        if len(value) > schema.get('maxProperties', 1 << 30):
            errs.append(f'{path}: too many members')
        for r in schema.get('required', []):
            if r not in value:
                errs.append(f'{path}: missing {r}')
        props = schema.get('properties', {})
        extra = schema.get('additionalProperties', True)
        for k, v in value.items():
            if k in props:
                errs += schema_errors(props[k], v, schemas, f'{path}.{k}')
            elif extra is False:
                errs.append(f'{path}: unexpected member {k}')
            elif isinstance(extra, dict):
                errs += schema_errors(extra, v, schemas, f'{path}.{k}')
    return errs


def strip_unknown(schema: Mapping, value: Any, schemas: Mapping[str, Mapping]) -> Any:
    """A copy of `value` without object members the schema does not declare (where additionalProperties is
    false), recursively. Values are otherwise unchanged; validation happens afterwards."""
    while '$ref' in schema and schema['$ref'] in schemas:
        merged = dict(schemas[schema['$ref']])
        merged.update({k: v for k, v in schema.items() if k != '$ref'})
        schema = merged
    if isinstance(value, dict):
        props = schema.get('properties', {})
        extra = schema.get('additionalProperties', True)
        out = {}
        for k, v in value.items():
            if k in props:
                out[k] = strip_unknown(props[k], v, schemas)
            elif extra is False:
                continue
            elif isinstance(extra, dict):
                out[k] = strip_unknown(extra, v, schemas)
            else:
                out[k] = v
        return out
    if isinstance(value, list) and isinstance(schema.get('items'), dict):
        return [strip_unknown(schema['items'], v, schemas) for v in value]
    return value


# --- loading -----------------------------------------------------------------------------------------------

def _read_json(path: str) -> Any:
    size = os.path.getsize(path)
    if size > MAX_FILE_BYTES:
        raise CatalogError('catalog_file_too_large', f'{path} is {size} bytes (limit {MAX_FILE_BYTES})')
    with open(path, 'rb') as f:
        raw = f.read()
    try:
        return json.loads(raw.decode('utf-8'))
    except (UnicodeDecodeError, ValueError) as e:
        raise CatalogError('catalog_malformed', f'{path}: {e}')


def catalog_files(root: str) -> List[str]:
    """Every catalog file, as sorted paths relative to `root`, excluding the manifest and its signature."""
    out = []
    for d, _, names in os.walk(root):
        for n in names:
            rel = os.path.relpath(os.path.join(d, n), root).replace(os.sep, '/')
            if rel in (MANIFEST, SIGNATURE) or rel.endswith('.md'):
                continue
            if not _SAFE_PATH.match(rel):
                raise CatalogError('catalog_unsafe_path', f'{rel}: only .json files with safe names are allowed')
            out.append(rel)
    return sorted(out)


def load_schemas(root: str) -> Dict[str, Mapping]:
    """Schemas by name: the file name without .schema.json, e.g. 'Application', 'opnmgr.alert-1'."""
    out = {}
    for rel in catalog_files(root):
        if rel.startswith('schemas/') and rel.endswith('.schema.json'):
            out[os.path.basename(rel)[:-len('.schema.json')]] = _read_json(os.path.join(root, rel))
    return out


class Catalog:
    """A loaded, validated catalog. Read-only, descriptive."""

    def __init__(self, root: str, applications: Dict[str, dict], profiles: Dict[str, dict],
                 schemas: Dict[str, Mapping], version: str):
        self.root, self.applications, self.profiles, self.schemas, self.version = (
            root, applications, profiles, schemas, version)

    def application(self, app_id_or_alias: str) -> Optional[dict]:
        key = (app_id_or_alias or '').strip().lower()
        if key in self.applications:
            return self.applications[key]
        for app in self.applications.values():
            if key in [a.lower() for a in app.get('aliases', [])]:
                return app
        return None

    def data_schema(self, profile_id: str, event_type: str) -> Optional[Mapping]:
        prof = self.profiles.get(profile_id)
        for ev in (prof or {}).get('events', []):
            if ev['type'] == event_type:
                return {'$ref': ev['data_schema']}
        return None

    def validate_event_data(self, profile_id: str, event_type: str, data: Any) -> List[str]:
        """SENDER check: `data` must match the schema exactly, with no undeclared member (a sender never sends
        what the profile does not define). A shape check only: never a substitute for authorization."""
        schema = self.data_schema(profile_id, event_type)
        if schema is None:
            return [f'{event_type} is not an event type of {profile_id}']
        return schema_errors(schema, data, self.schemas)

    def receive_event_data(self, profile_id: str, event_type: str, data: Any) -> Tuple[Any, List[str]]:
        """RECEIVER check (PROTOCOL.md §3: unknown fields MUST be ignored): drop every member the schema does not
        declare - so it is never stored or shown - then validate what is left. Returns (cleaned data, errors);
        a non-empty error list means the event is refused (400, permanent)."""
        schema = self.data_schema(profile_id, event_type)
        if schema is None:
            return None, [f'{event_type} is not an event type of {profile_id}']
        cleaned = strip_unknown(schema, data, self.schemas)
        return cleaned, schema_errors(schema, cleaned, self.schemas)


def load_catalog(root: str) -> Catalog:
    """Load and fully validate a catalog directory. Raises CatalogError on anything wrong."""
    schemas = load_schemas(root)
    for need in ('Application', 'IntegrationProfile', 'Manifest'):
        if need not in schemas:
            raise CatalogError('catalog_incomplete', f'schemas/{need}.schema.json missing')
    apps: Dict[str, dict] = {}
    profiles: Dict[str, dict] = {}
    for rel in catalog_files(root):
        doc = _read_json(os.path.join(root, rel))
        if rel.startswith('applications/'):
            errs = schema_errors(schemas['Application'], doc, schemas)
            if errs:
                raise CatalogError('catalog_invalid', f'{rel}: ' + '; '.join(errs[:5]))
            if rel != f'applications/{doc["id"]}.json':
                raise CatalogError('catalog_invalid', f'{rel}: file name must be applications/{doc["id"]}.json')
            apps[doc['id']] = doc
        elif rel.startswith('integration-profiles/'):
            errs = schema_errors(schemas['IntegrationProfile'], doc, schemas)
            if errs:
                raise CatalogError('catalog_invalid', f'{rel}: ' + '; '.join(errs[:5]))
            profiles[doc['id']] = doc
    _check_consistency(apps, profiles, schemas)
    version = ''
    mpath = os.path.join(root, MANIFEST)
    if os.path.exists(mpath):
        version = str(_read_json(mpath).get('catalog_version', ''))
    return Catalog(root, apps, profiles, schemas, version)


def _check_consistency(apps: Mapping[str, dict], profiles: Mapping[str, dict], schemas: Mapping) -> None:
    seen_alias: Dict[str, str] = {}
    for app_id, app in apps.items():
        for name in [app_id] + [a.lower() for a in app.get('aliases', [])]:
            if name in seen_alias and seen_alias[name] != app_id:
                raise CatalogError('catalog_invalid', f'identifier {name!r} used by {seen_alias[name]} and {app_id}')
            seen_alias[name] = app_id
        connect = app.get('connect') or {}
        # An application that does not implement the protocol cannot advertise anything as usable.
        if connect.get('status') in ('planned', 'unsupported', 'deprecated'):
            for item in connect.get('scopes', []) + connect.get('events', []) + connect.get('profiles', []):
                if item.get('status') in ('available', 'preview'):
                    raise CatalogError('catalog_invalid',
                                       f'{app_id}: {item} is advertised as usable but Connect is {connect["status"]}')
            if connect.get('quick_connect') in ('available', 'preview'):
                raise CatalogError('catalog_invalid', f'{app_id}: Quick Connect advertised without Connect support')
        for p in connect.get('profiles', []):
            if p['id'] not in profiles:
                raise CatalogError('catalog_invalid', f'{app_id}: unknown profile {p["id"]}')
            if app_id not in profiles[p['id']]['applications']:
                raise CatalogError('catalog_invalid', f'{app_id}: not a participant of {p["id"]}')
    for pid, prof in profiles.items():
        for a in prof['applications']:
            if a not in apps:
                raise CatalogError('catalog_invalid', f'{pid}: unknown application {a}')
        for ev in prof['events']:
            if ev['data_schema'] not in schemas:
                raise CatalogError('catalog_invalid', f'{pid}: {ev["type"]} data schema {ev["data_schema"]} missing')
            if ev['sender'] not in prof['applications'] or ev['receiver'] not in prof['applications']:
                raise CatalogError('catalog_invalid', f'{pid}: {ev["type"]} sender/receiver not participants')


# --- manifest, signature, verification ----------------------------------------------------------------------

def build_manifest(root: str, catalog_version: str) -> dict:
    load_catalog(root)  # never publish an invalid catalog
    files = []
    for rel in catalog_files(root):
        with open(os.path.join(root, rel), 'rb') as f:
            files.append({'path': rel, 'sha256': sha256_hex(f.read())})
    return {'schema': MANIFEST_SCHEMA, 'catalog_version': catalog_version, 'files': files}


def manifest_digest(manifest: Mapping) -> str:
    """The value a host pins for its bundled catalog: sha256 of the canonical JSON manifest."""
    return sha256_hex(canonical_bytes(manifest))


def sign_manifest(manifest: Mapping, key: Ed25519PrivateKey) -> dict:
    return {'schema': SIGNATURE_SCHEMA, 'alg': 'EdDSA', 'kid': thumbprint(key),
            'manifest_sha256': manifest_digest(manifest),
            'signature': b64url(key.sign(canonical_bytes(manifest)))}


def _trusted_by_kid(trusted: Iterable[Ed25519PublicKey]) -> Dict[str, Ed25519PublicKey]:
    return {thumbprint(k): k for k in trusted}


def verify_release(root: str, *, trusted_keys: Sequence[Ed25519PublicKey] = (),
                   pinned_manifest_sha256: Optional[str] = None, min_version: Optional[str] = None) -> Catalog:
    """Verify a catalog release directory before use. At least one trust anchor is required: a signature by one
    of `trusted_keys` (configured by the host, never read from the catalog), or the host's pinned manifest
    digest for its bundled copy. Then every file must match the manifest exactly (no missing, extra or changed
    file), the catalog must validate, and its version must not be older than `min_version` (rollback guard;
    an explicit administrator rollback passes the older version as min_version)."""
    if not trusted_keys and not pinned_manifest_sha256:
        raise CatalogError('catalog_untrusted', 'no trusted release key and no pinned manifest digest configured')
    mpath = os.path.join(root, MANIFEST)
    if not os.path.exists(mpath):
        raise CatalogError('catalog_unsigned', 'manifest.json missing')
    manifest = _read_json(mpath)
    digest = manifest_digest(manifest)
    trusted = False
    if pinned_manifest_sha256:
        if digest != pinned_manifest_sha256.lower():
            raise CatalogError('catalog_digest_mismatch', 'manifest does not match the pinned digest')
        trusted = True
    if trusted_keys and not trusted:
        spath = os.path.join(root, SIGNATURE)
        if not os.path.exists(spath):
            raise CatalogError('catalog_unsigned', 'manifest.sig.json missing')
        sig = _read_json(spath)
        if not isinstance(sig, dict) or sig.get('schema') != SIGNATURE_SCHEMA or sig.get('alg') != 'EdDSA':
            raise CatalogError('catalog_bad_signature', 'signature document malformed or not EdDSA')
        key = _trusted_by_kid(trusted_keys).get(str(sig.get('kid', '')))
        if key is None:
            raise CatalogError('catalog_bad_signature', 'signed by a key that is not trusted')
        if sig.get('manifest_sha256') != digest:
            raise CatalogError('catalog_bad_signature', 'signature names a different manifest')
        try:
            key.verify(from_b64url(str(sig.get('signature', ''))), canonical_bytes(manifest))
        except (InvalidSignature, ValueError, TypeError):
            raise CatalogError('catalog_bad_signature', 'signature does not verify')
    schemas = load_schemas(root)
    errs = schema_errors(schemas.get('Manifest', {'type': 'object'}), manifest, schemas)
    if errs:
        raise CatalogError('catalog_invalid', 'manifest: ' + '; '.join(errs[:5]))
    listed = {f['path']: f['sha256'] for f in manifest['files']}
    actual = catalog_files(root)
    if sorted(listed) != actual:
        missing, extra = sorted(set(listed) - set(actual)), sorted(set(actual) - set(listed))
        raise CatalogError('catalog_files_mismatch', f'missing {missing}, unlisted {extra}')
    for rel, want in listed.items():
        with open(os.path.join(root, rel), 'rb') as f:
            if sha256_hex(f.read()) != want:
                raise CatalogError('catalog_files_mismatch', f'{rel} changed after signing')
    if min_version is not None and _version_key(manifest['catalog_version']) < _version_key(min_version):
        raise CatalogError('catalog_rollback', f'{manifest["catalog_version"]} is older than {min_version}')
    return load_catalog(root)


def _version_key(v: str) -> Tuple[int, ...]:
    if not re.match(r'^\d+\.\d+\.\d+$', v or ''):
        raise CatalogError('catalog_invalid', f'catalog version {v!r} is not MAJOR.MINOR.PATCH')
    return tuple(int(x) for x in v.split('.'))


def public_key_from_raw_b64url(s: str) -> Ed25519PublicKey:
    return Ed25519PublicKey.from_public_bytes(from_b64url(s))


def raw_b64url(key) -> str:
    return b64url(raw_public(key))


# --- review of changes between releases ----------------------------------------------------------------------

def capability_expansions(old: Catalog, new: Catalog) -> List[str]:
    """What a newer catalog claims that the older one did not: a new application, a stronger status, a new
    scope, event, profile, Quick Connect or a higher-risk scope tier. A host shows these to an administrator
    before accepting the upgrade; nothing here changes any connection either way."""
    out: List[str] = []
    for app_id, app in new.applications.items():
        before = old.applications.get(app_id)
        if before is None:
            out.append(f'{app_id}: new application ({app["status"]})')
            continue
        if _STATUS_RANK[app['status']] > _STATUS_RANK[before['status']]:
            out.append(f'{app_id}: status {before["status"]} -> {app["status"]}')
        nc, oc = app.get('connect') or {}, before.get('connect') or {}
        for field in ('status', 'quick_connect'):
            if nc.get(field) in _STATUS_RANK and _STATUS_RANK.get(nc.get(field), 0) > _STATUS_RANK.get(oc.get(field), 0):
                out.append(f'{app_id}: connect.{field} {oc.get(field)} -> {nc.get(field)}')
        for kind, key in (('scopes', 'scope'), ('events', 'type'), ('profiles', 'id')):
            prev = {i[key]: i for i in oc.get(kind, [])}
            for item in nc.get(kind, []):
                p = prev.get(item[key])
                if p is None:
                    out.append(f'{app_id}: new {kind[:-1]} {item[key]} ({item.get("status")})')
                elif _STATUS_RANK.get(item.get('status'), 0) > _STATUS_RANK.get(p.get('status'), 0):
                    out.append(f'{app_id}: {kind[:-1]} {item[key]} {p.get("status")} -> {item.get("status")}')
                if kind == 'scopes' and item.get('risk') != (p or {}).get('risk') and p is not None:
                    out.append(f'{app_id}: scope {item[key]} risk {p.get("risk")} -> {item.get("risk")}')
    for pid in new.profiles:
        if pid not in old.profiles:
            out.append(f'new integration profile {pid}')
    return out


# --- public-data guard -----------------------------------------------------------------------------------------

_DOC_V4 = (re.compile(r'^192\.0\.2\.'), re.compile(r'^198\.51\.100\.'), re.compile(r'^203\.0\.113\.'))
_PATTERNS = [
    ('private_key', re.compile(r'-----BEGIN [A-Z ]*PRIVATE KEY-----')),
    ('jwt_or_jws', re.compile(r'\beyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.')),
    ('bearer_token', re.compile(r'(?i)\b(bearer|dpop)\s+[A-Za-z0-9._~+/-]{16,}')),
    ('pairing_code', re.compile(r'\b[0-9A-HJKMNP-TV-Z]{5}-[0-9A-HJKMNP-TV-Z]{5}\b')),
    ('secret_member', re.compile(r'"(api_key|api_secret|password|passwd|secret|token|private_key|psk|client_secret)"\s*:\s*"[^"]{4,}"', re.I)),
]
_IPV4 = re.compile(r'(?<![\d.])(\d{1,3}(?:\.\d{1,3}){3})(?![\d.])')
_URL = re.compile(r'https?://([A-Za-z0-9.-]+)')
_EMAIL = re.compile(r'[A-Za-z0-9._%+-]+@([A-Za-z0-9.-]+\.[A-Za-z]{2,})')
_ALLOWED_HOSTS = ('github.com', 'json-schema.org')


def sensitive_findings(root: str) -> List[str]:
    """Anything in the catalog that does not belong in public metadata: keys, tokens, pairing codes, secret
    members, non-documentation IP addresses, e-mail addresses or URLs other than public project pages and
    example/test names. Run by CI; a host MAY run it on an imported catalog."""
    out = []
    for rel in catalog_files(root):
        with open(os.path.join(root, rel), encoding='utf-8') as f:
            text = f.read()
        for name, rx in _PATTERNS:
            if rx.search(text):
                out.append(f'{rel}: looks like a {name}')
        for ip in _IPV4.findall(text):
            if not any(r.match(ip) for r in _DOC_V4) and not re.match(r'^\d+\.\d+\.\d+$', ip):
                out.append(f'{rel}: IPv4 address {ip} outside the documentation ranges')
        for host in _URL.findall(text):
            h = host.lower()
            if h not in _ALLOWED_HOSTS and not h.endswith(('.example', '.test', '.invalid')) and not re.search(r'\.example\.(com|org|net|test)$', h) and h != 'example.com':
                out.append(f'{rel}: URL host {host} is not a public project page or an example name')
        for dom in _EMAIL.findall(text):
            d = dom.lower()
            if not (d.endswith(('.example', '.test', '.invalid')) or d in ('example.com', 'example.org', 'example.net')):
                out.append(f'{rel}: e-mail address at {dom}')
    return out
