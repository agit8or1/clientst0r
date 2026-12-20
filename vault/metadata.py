"""Sensitive metadata of standard (server-side) vault entries — roadmap 151.17.

An install-wide, administrator-set policy (``VaultMetadataPolicy``) decides which
metadata columns of ``vault.Password`` are stored encrypted:

* ``notes``: plaintext (default) or encrypted — encrypted notes are not searchable;
* ``username`` and the connection details ``database_host``, ``database_name``,
  ``ssh_host``, ``email_server``, ``domain``: plaintext (default) or encrypted with
  an exact-match **blind index** (``<field>_bidx``).

Encrypted values use the ``secret_fields`` envelope (``enc2$``, AES-256-GCM under
the field-secrets key derived from APP_MASTER_KEY, AAD ``vault.Password.<field>``);
the Python attribute stays the clear value (``MetadataTextField``), so pages,
forms, the API and exports keep working. The blind index is
``HMAC-SHA256(k, normalise(value))`` truncated to 16 bytes (32 hex), with
``k = HMAC-SHA256(HKDF(APP_MASTER_KEY, 'cs0r-bidx-v1'), '<customer id>|<field>')``:
equal values in different customers do not match, and the index reveals only
equality inside one customer and field (documented in docs/VAULT_SECURITY.md).

Changing the policy affects writes from then on; existing rows are converted only
by an administrator with ``manage.py vault_protect_metadata`` (dry run by default).
Search (vault list, global search, REST ``search``) uses ``search_q``: plaintext
columns by substring, encrypted columns by exact blind-index match only, and an
encrypted value is never matched by a substring of its ciphertext. The mobile API
no longer searches notes at all.
"""
from __future__ import annotations

import time

import hashlib
import hmac
import threading
import unicodedata

from django.db.models import Q

NOTES_FIELD = 'notes'
INDEXED_FIELDS = ('username', 'database_host', 'database_name', 'ssh_host', 'email_server', 'domain')
METADATA_FIELDS = (NOTES_FIELD,) + INDEXED_FIELDS
SEALED_PREFIXES = ('enc2$', 'enc3$')
BIDX_CONTEXT = b'cs0r-bidx-v1'

_cache = threading.local()


def aad_for(field):
    return f'vault.Password.{field}'


# --- policy -------------------------------------------------------------------------

def _load():
    from .models_metadata import VaultMetadataPolicy
    row = VaultMetadataPolicy.objects.filter(pk=1).first()
    if row is None:
        return frozenset()
    out = set(f for f in (row.encrypted_fields or []) if f in INDEXED_FIELDS)
    if row.notes_encrypted:
        out.add(NOTES_FIELD)
    return frozenset(out)


def encrypted_fields() -> frozenset:
    """The columns stored encrypted now. Cached per thread for the current policy
    generation, so a change made on one worker applies on every worker from the
    next request (vault.generation)."""
    from .generation import read_policy_generation
    try:
        generation = read_policy_generation()
    except Exception:  # noqa: BLE001 - state unreadable: re-read the policy
        generation = None
    cached = getattr(_cache, 'value', None)
    if cached is not None and generation is not None and cached[0] == generation:
        return cached[1]
    value = _load()
    _cache.value = (generation, value)
    return value


def clear_cache():
    _cache.value = None
    _cache.search = None


def is_encrypted(field) -> bool:
    return field in encrypted_fields()


# --- blind index ----------------------------------------------------------------------

def normalise(value) -> str:
    return unicodedata.normalize('NFKC', str(value or '')).strip().lower()


def _base_key() -> bytes:
    from .encryption_v2 import derive_key
    return derive_key(BIDX_CONTEXT)


def blind_index(organization_id, field, value) -> str:
    """32 hex characters, or '' for an empty value."""
    norm = normalise(value)
    if not norm:
        return ''
    key = hmac.new(_base_key(), f'{organization_id}|{field}'.encode(), hashlib.sha256).digest()
    return hmac.new(key, norm.encode('utf-8'), hashlib.sha256).hexdigest()[:32]


def bidx_column(field) -> str:
    return f'{field}_bidx'


def apply_indexes(password):
    """Set (or clear) the blind indexes of ``password`` from its clear values."""
    enc = encrypted_fields()
    for field in INDEXED_FIELDS:
        value = getattr(password, field, '') or ''
        setattr(password, bidx_column(field),
                blind_index(password.organization_id, field, value) if field in enc and value else '')


# --- search ---------------------------------------------------------------------------

def _not_sealed(field):
    q = Q()
    for prefix in SEALED_PREFIXES:
        q &= ~Q(**{f'{field}__startswith': prefix})
    return q


SEARCH_POLICY_SECONDS = 30


def _search_policy() -> frozenset:
    """The policy as search sees it: re-read at most every SEARCH_POLICY_SECONDS
    per thread, so a search page pays no policy query on most requests. Search
    only decides whether to look up blind indexes; storage (seal or not) always
    uses encrypted_fields() with the current generation."""
    cached = getattr(_cache, 'search', None)
    now = time.monotonic()
    if cached is not None and now - cached[0] < SEARCH_POLICY_SECONDS:
        return cached[1]
    value = encrypted_fields()
    _cache.search = (now, value)
    return value


def search_q(term, fields, *, organization_ids=None) -> Q:
    """Rows matching ``term`` in ``fields`` (any of them). Metadata stored in
    clear by substring as before; a stored ciphertext is never matched by
    substring (row by row, whatever the policy says now). Indexed fields also
    match exactly through their blind index (per customer, so
    ``organization_ids`` — the customers the caller may search — bounds the
    lookups; with None every customer, and only for fields the policy encrypts).
    Encrypted notes are not searchable."""
    from core.models import Organization
    cond = Q()
    org_ids = organization_ids
    for field in fields:
        if field not in METADATA_FIELDS:
            cond |= Q(**{f'{field}__icontains': term})
            continue
        cond |= Q(**{f'{field}__icontains': term}) & _not_sealed(field)
        if field not in INDEXED_FIELDS or not normalise(term):
            continue
        if org_ids is None:
            if field not in _search_policy():
                continue
            org_ids = list(Organization.objects.values_list('pk', flat=True))
        # The customer is part of the index key, so one IN list is exact: a value
        # indexed for customer A never equals the index of the same term for B.
        cond |= Q(**{f'{bidx_column(field)}__in': [blind_index(o, field, term) for o in org_ids]})
    return cond
