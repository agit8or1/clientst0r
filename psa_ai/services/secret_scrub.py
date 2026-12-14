"""
Vault secrets never reach an AI provider (117.21, reworked 51.145).

The boundary is structural: no AI context builder reads vault entries.
Prompts are built from explicit allowlists (ticket subject, public
conversation, asset summary, RMM status, document bodies the user chose);
evidence and observation documents list vault data as "never included".

This module used to decrypt every stored password and license key of the
customer and remove exact matches from AI text. That was withdrawn:

  * decrypting vault entries only to scrub AI requests is not allowed;
  * matching against stored values turns every AI feature into a guessing
    oracle (a refusal, a "[REDACTED VAULT SECRET]" marker or a redaction
    count tells the user that a candidate string is a stored secret).

What remains is generic, pattern-based redaction of free text as a second
net: private keys, API-key prefixes, bearer tokens and "password: ..."
phrases. It never looks at the vault, so its result depends only on the
text itself and reveals nothing about stored values.

`org_secrets` is kept for callers that still import it; it returns an
empty list and touches no vault row.

Every function here runs inside `vault.ai_boundary.no_vault_decrypt`
(151.15): a vault record decrypt reached from the scrub path raises instead
of running, so matching stored values can never come back unnoticed.
"""
from __future__ import annotations

import re
from typing import Dict, Iterable, List, Optional, Tuple

from vault.ai_boundary import vault_free

REPLACEMENT = '[REDACTED]'

# Credential-shaped patterns only (no e-mail, phone or card rewriting, so
# prompts keep their meaning). Mirrors the credential subset of
# psa_ai.services.evidence and docs.services.ai_guard.
_CREDENTIAL_PATTERNS: List[Tuple[re.Pattern, str]] = [
    (re.compile(r'-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----.*?(?:-----END [A-Z0-9 ]*PRIVATE KEY-----|$)', re.S),
     '[REDACTED PRIVATE KEY]'),
    (re.compile(r'\b(?:sk-ant-|sk-|rk_|ghp_|gho_|xox[abpr]-)[A-Za-z0-9_-]{16,}\b'), '[REDACTED KEY]'),
    (re.compile(r'\bAKIA[0-9A-Z]{16}\b'), '[REDACTED KEY]'),
    (re.compile(r'\beyJ[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]{10,}\b'), '[REDACTED TOKEN]'),
    (re.compile(r'(?i)\b(authorization:\s*(?:bearer|basic))\s+\S+'), r'\1 [REDACTED]'),
    (re.compile(r'(?i)\b(pass(?:word|wd|phrase)?|pwd|api[ _-]?key)\b(\s*(?:is|[:=])\s*)(\S{4,})'),
     r'\1\2[REDACTED]'),
]


@vault_free('ai_scrub')
def org_secrets(organization) -> List[str]:
    """Withdrawn (51.145): always empty. Vault entries are never decrypted
    to scrub AI text."""
    return []


@vault_free('ai_scrub')
def scrub_patterns(text, counts: Optional[Dict[str, int]] = None):
    """`text` with credential-shaped substrings replaced. Independent of
    any stored value."""
    if not text:
        return text
    for pattern, repl in _CREDENTIAL_PATTERNS:
        text, n = pattern.subn(repl, text)
        if n and counts is not None:
            counts['credential_pattern'] = counts.get('credential_pattern', 0) + n
    return text


@vault_free('ai_scrub')
def scrub(text, secrets: Iterable[str] = (), counts: Optional[Dict[str, int]] = None) -> str:
    """Pattern redaction of `text`. `secrets` is ignored (kept for the old
    signature); stored vault values are never matched."""
    return scrub_patterns(text, counts)


@vault_free('ai_scrub')
def scrub_for_org(organization, *texts: str, counts: Optional[Dict[str, int]] = None):
    """Pattern-scrub several strings bound for a model. Returns a tuple. The
    customer is not used to look anything up."""
    return tuple(scrub_patterns(t, counts) for t in texts)
