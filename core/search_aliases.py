"""Search aliases (113.25): the one list of abbreviations and synonyms the
command palette and the search page understand, and the ticket number forms
people type.

A word typed in a search also matches the other words of its group, so "pw"
finds a document titled "Password rotation" and "domain controller" finds
the asset named "DC01". Groups are symmetric: every member expands to every
other member. Keep entries lower case; a member with a space is matched as a
phrase. Add groups here only — core.tests.test_search_fulltext checks the
list stays well formed.

Aliases only widen which words match; scoping always comes first, so an
alias can never surface a record the user could not already find by typing
its exact name.
"""
from __future__ import annotations

import re

ALIAS_GROUPS = (
    ('pw', 'pwd', 'password', 'passwords', 'credential', 'credentials', 'login'),
    ('fw', 'firewall', 'firewalls'),
    ('dc', 'domain controller'),
    ('ad', 'active directory'),
    ('dns', 'name server'),
    ('dhcp', 'address pool'),
    ('vpn', 'virtual private network', 'remote access'),
    ('pqc', 'post quantum', 'post-quantum', 'quantum safe'),
    ('crypto', 'cryptography', 'cryptographic'),
    ('ap', 'wap', 'access point', 'wireless access point'),
    ('wifi', 'wi-fi', 'wireless', 'wlan', 'ssid'),
    ('sw', 'switch', 'switches'),
    ('rtr', 'router', 'routers'),
    ('srv', 'svr', 'server', 'servers'),
    ('ws', 'workstation', 'workstations', 'desktop', 'desktops'),
    ('nas', 'network storage'),
    ('ups', 'battery backup'),
    ('printer', 'printers', 'mfp', 'copier'),
    ('o365', 'm365', 'office 365', 'microsoft 365'),
    ('mfa', '2fa', 'two factor', 'multi factor'),
    ('kb', 'knowledge base', 'article', 'articles'),
    ('doc', 'docs', 'document', 'documents', 'documentation'),
    ('ip', 'ip address'),
    ('sn', 'serial', 'serial number'),
    ('mac', 'mac address'),
    ('cert', 'certs', 'certificate', 'certificates', 'ssl', 'tls'),
    ('backup', 'backups', 'bkp'),
    ('pbx', 'phone system', 'voip'),
    ('isp', 'internet provider', 'internet circuit'),
    ('lic', 'license', 'licenses', 'licence', 'licences'),
)

# word -> the other members of its group(s)
_INDEX: dict[str, tuple[str, ...]] = {}


def _build_index():
    index: dict[str, list[str]] = {}
    for group in ALIAS_GROUPS:
        for member in group:
            bucket = index.setdefault(member, [])
            for other in group:
                if other != member and other not in bucket:
                    bucket.append(other)
    return {k: tuple(v) for k, v in index.items()}


_INDEX.update(_build_index())

MAX_WORDS = 8
_WORD = re.compile(r'[\w@.\-]+', re.UNICODE)


def expand(term: str) -> tuple[str, ...]:
    """The other spellings of `term` (lower case), not including `term`."""
    return _INDEX.get((term or '').strip().casefold(), ())


def words(query: str) -> list[str]:
    """The query's words, lower case, at most MAX_WORDS. Punctuation that
    belongs inside hostnames, addresses and e-mail stays in the word."""
    out = []
    for w in _WORD.findall((query or '').casefold()):
        w = w.strip('.-')
        if w and w not in out:
            out.append(w)
    return out[:MAX_WORDS]


def word_variants(query: str) -> list[tuple[str, ...]]:
    """Per word of `query`: (word, *aliases). A two-word alias typed as two
    words ("domain controller") also counts as one alias term."""
    ws = words(query)
    whole = expand(query)
    if whole and len(ws) > 1:
        # The whole query is an alias ("domain controller" -> "dc"): one
        # term whose variants are the phrase and its group.
        return [((query or '').strip().casefold(),) + whole]
    return [(w,) + expand(w) for w in ws]


def whole_query_aliases(query: str) -> tuple[str, ...]:
    """Aliases of the whole query typed as one term ("fw" -> "firewall" ...)."""
    return expand(query)


# Ticket numbers are PSA-YYYY-NNNNNN. People type "#123", "T-123", "t123",
# "ticket 123", "PSA-123" or just "123".
# The prefix and the spaces after it cannot overlap, so matching is linear (117.83).
# Matched against the stripped query.
_TICKET = re.compile(r'^(?:#|t-?|tkt-?|ticket(?:\s*#)?|psa-?)?\s*0*(\d{1,6})$', re.IGNORECASE)
_TICKET_MAX_LEN = 64


def ticket_number(query: str) -> int | None:
    """The ticket sequence number a short form refers to, or None."""
    if len(query or '') > _TICKET_MAX_LEN:
        return None
    m = _TICKET.match((query or '').strip())
    if not m:
        return None
    n = int(m.group(1))
    return n if n > 0 else None


def ticket_number_suffix(query: str) -> str | None:
    """The ticket-number ending ("-000123") a short form refers to."""
    n = ticket_number(query)
    return None if n is None else f'-{n:06d}'
