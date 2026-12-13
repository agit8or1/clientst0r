"""Security state that `vault.policy.decide()` reads (151.1 adapters, filled by WP-03 / WP-07 / WP-10).

These are the only functions `decide()` uses to learn about state that other
work packages own. Until those packages land they answer "nothing active":
no lockdown, no suspension, generation 0, no hardware-key rule, no approved
hardware credential. Each function keeps its signature when it is filled in,
so `vault/policy.py` does not change when the models arrive.

Contract (for the implementers):

* ``active_lockdowns(req)`` -> sequence of objects with ``pk`` and ``scope``
  (and optionally ``reason``) for every active lockdown matching the request's
  install, customer, user, credential, classification or channel. Must be
  cheap: one generation read plus a per-process snapshot (ARCHITECTURE §7.3).
* ``active_suspension(req)`` -> an object with ``pk`` (and optionally
  ``until``) when the actor is suspended for the request's channel, else None.
* ``policy_generation()`` -> int, the current ``VaultPolicyGeneration`` value;
  ``disclose()`` compares two reads to detect a policy change mid-transaction.
* ``hardware_key_required_for(req)`` -> bool, a ``HardwareKeyRequirement`` row
  applies and the global mode is ``enforced_by_rules`` (WP-07).
* ``hardware_credential_approved(user, credential_pk)`` -> bool, the passkey
  is an approved hardware key, not revoked, no clone warning (WP-07). Checked
  on every use so a revocation applies at once.

Any exception raised here makes `decide()` refuse with ``policy_unavailable``
(fail closed).
"""
from __future__ import annotations


def active_lockdowns(req):
    return ()


def active_suspension(req):
    return None


def policy_generation() -> int:
    return 0


def hardware_key_required_for(req) -> bool:
    return False


def hardware_credential_approved(user, credential_pk) -> bool:
    # No approved-authenticator registry yet: nothing qualifies (fail closed).
    return False
