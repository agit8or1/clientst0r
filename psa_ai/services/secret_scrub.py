"""
Vault secrets never reach an AI provider (117.21).

Pattern redaction (evidence.redact, service_intelligence.ai_safety.redact)
catches secrets that *look* like secrets: private keys, API-key prefixes,
"password: ..." phrases. It cannot recognise a customer's real password
pasted into a ticket on its own ("the new one is Spring2026!Lobby").

This module removes every exact occurrence of the customer's stored vault
secrets (passwords and license keys of the customer's shared vault
entries) from text bound for a model. It runs in the web process, which
holds the master key, wherever a prompt or stored evidence is built:

  * psa_ai.services.policy_call.complete_for_org — every synchronous
    policy-stack call (reply drafts, actions, triage, handoff, Service
    Intelligence, Customer 360, Pricing Advisor);
  * psa_ai.services.evidence.build_evidence — "Analyze ticket" evidence
    (stored, then sent by the gateway worker, which has no master key);
  * psa_ai.services.troubleshoot._Masker — AI Troubleshoot observations;
  * the install-wide documentation / asset AI paths (docs.services).

Only secrets of at least MIN_SECRET_LENGTH characters are matched, so
trivial values ("1234") cannot blank out ordinary words. The list is
decrypted per call and never stored, logged or cached.
"""
from __future__ import annotations

import logging
from typing import Dict, Iterable, List, Optional

logger = logging.getLogger('psa_ai')

MIN_SECRET_LENGTH = 6
MAX_ENTRIES = 5000
REPLACEMENT = '[REDACTED VAULT SECRET]'


def org_secrets(organization) -> List[str]:
    """The customer's vault secrets, longest first. Personal-vault entries
    are not included: they belong to a user, not the customer, and no AI
    path reads them. Entries that cannot be decrypted are skipped."""
    if organization is None:
        return []
    org_id = getattr(organization, 'pk', organization)
    from vault.models import Password
    values = set()
    rows = (Password.objects.filter(organization_id=org_id, is_personal=False)
            .only('id', 'organization_id', 'encrypted_password', 'license_key')[:MAX_ENTRIES])
    for pw in rows:
        for getter in (pw.get_password, lambda pw=pw: pw.license_key):
            try:
                value = getter()
            except Exception:
                continue
            if isinstance(value, str):
                value = value.strip()
                if len(value) >= MIN_SECRET_LENGTH:
                    values.add(value)
    return sorted(values, key=len, reverse=True)


def scrub(text, secrets: Iterable[str], counts: Optional[Dict[str, int]] = None) -> str:
    """`text` with every occurrence of each secret replaced."""
    if not text:
        return text
    for secret in secrets:
        if secret and secret in text:
            n = text.count(secret)
            text = text.replace(secret, REPLACEMENT)
            if counts is not None:
                counts['vault_secret'] = counts.get('vault_secret', 0) + n
    return text


def scrub_for_org(organization, *texts: str, counts: Optional[Dict[str, int]] = None):
    """Scrub several strings against one customer's vault. Returns a tuple."""
    secrets = org_secrets(organization)
    if not secrets:
        return tuple(texts)
    out = tuple(scrub(t, secrets, counts) for t in texts)
    if counts and counts.get('vault_secret'):
        logger.info('Removed %s vault secret occurrence(s) from an AI request for customer %s',
                    counts['vault_secret'], getattr(organization, 'pk', organization))
    return out
