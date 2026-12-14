"""Server-side use of vault secrets by unattended jobs (151.9, ARCHITECTURE §1.4).

A scheduled breach scan or a network-configuration collection reads a vault
secret on the server and never hands it to a person. Such reads go through
the central policy as ``decide(channel='system', purpose='automated',
action='server_use')`` and through this module, which

* screens every credential first: lockdown (install, customer, credential,
  classification), the classification's ``server_use_allowed`` (False for
  Critical by default), host-proof protection (the server cannot and must not
  read it) and, when a person started the job, a lockdown or suspension that
  names that person;
* writes **one** durable audit row per job (``require_audit``) before the
  first secret is decrypted, with what was permitted and what was refused and
  why (codes and entry ids, never titles or values); when that row cannot be
  written nothing is decrypted (fail closed);
* decides again immediately before each read, so a lockdown that starts
  while a job runs stops it at the next credential;
* is never counted toward human disclosure thresholds (``purpose='automated'``).

Usage (a job over many entries)::

    use = ServerUse('breach_scan', description='Scheduled password breach scan')
    allowed = use.screen(Password.objects.all())
    use.begin()                       # the audit row; raises ServerUseAuditError
    for entry in allowed:
        try:
            plaintext = use.read(entry, entry.get_password)
        except ServerUseRefused:
            continue                  # refused since screening; audited

One credential (``server_disclose``) does all three steps.
"""
from __future__ import annotations

import logging

from .policy import CODE_CHANNEL_NOT_ALLOWED, CODE_LOCKDOWN_ACTIVE, CODE_VAULT_SUSPENDED, AccessRequest, \
    Decision, OUTCOME_DENY, audit_denial, decide

logger = logging.getLogger('vault')

CODE_HOST_PROOF = 'host_proof'
HOST_PROOF_MESSAGE = 'Host-proof credentials cannot be read by the server.'
SERVER_USE_LOCKDOWN_MESSAGE = 'The vault is locked down for this credential; unattended use is paused.'
SERVER_USE_REFUSED_MESSAGES = {
    CODE_LOCKDOWN_ACTIVE: SERVER_USE_LOCKDOWN_MESSAGE,
    CODE_CHANNEL_NOT_ALLOWED: ('The credential\'s classification does not allow the server to use it '
                               'unattended.'),
    CODE_HOST_PROOF: HOST_PROOF_MESSAGE,
    CODE_VAULT_SUSPENDED: 'Vault access of the person who started this job is suspended pending review.',
}
AUDIT_ID_LIMIT = 500  # entry ids listed in the job's audit row (counts are always complete)


class ServerUseRefused(Exception):
    """The policy refused server use of one credential. Carries the decision;
    the message is a public sentence (no secret, no title)."""

    def __init__(self, decision):
        self.decision = decision
        self.code = decision.code
        super().__init__(refusal_message(decision))


class ServerUseAuditError(Exception):
    """The job's audit row could not be written; nothing was decrypted."""


def refusal_message(decision) -> str:
    return SERVER_USE_REFUSED_MESSAGES.get(decision.code) or decision.reason or 'Server use refused.'


def _system_request(credential):
    return AccessRequest(user=None, request=None, channel='system', action='server_use',
                         credential=credential, purpose='automated')


def _deny(code, message, status=403, policy=None):
    return Decision(outcome=OUTCOME_DENY, code=code, reason=message, policy=policy, status=status)


def decide_server_use(credential, *, actor=None) -> Decision:
    """The policy's answer for an unattended read of `credential`. Never
    raises; an error is a refusal (decide() fails closed)."""
    if getattr(credential, 'protection', 'server') == 'host_proof':
        return _deny(CODE_HOST_PROOF, HOST_PROOF_MESSAGE)
    decision = decide(_system_request(credential))
    if not decision.allowed or actor is None:
        return decision
    # A person started the job (a "collect now" button): a lockdown or a
    # suspension that names that person stops it too.
    try:
        from . import policy_state
        if policy_state.active_lockdowns_for(user=actor, organization=getattr(credential, 'organization_id', None),
                                             password=credential, channel='system'):
            return _deny(CODE_LOCKDOWN_ACTIVE, SERVER_USE_LOCKDOWN_MESSAGE, 423, decision.policy)
        if policy_state.active_suspension(actor) is not None:  # any suspension of the person
            return _deny(CODE_VAULT_SUSPENDED, SERVER_USE_REFUSED_MESSAGES[CODE_VAULT_SUSPENDED], 429,
                         decision.policy)
    except Exception as exc:  # noqa: BLE001 - cannot verify: refuse
        from .policy import CODE_POLICY_UNAVAILABLE, POLICY_UNAVAILABLE_MESSAGE
        logger.warning('Vault server-use check failed (%s); refused', type(exc).__name__)
        return _deny(CODE_POLICY_UNAVAILABLE, POLICY_UNAVAILABLE_MESSAGE, 503, decision.policy)
    return decision


class ServerUse:
    """One unattended job's use of vault secrets (see the module doc)."""

    def __init__(self, job, *, description, actor=None, organization=None, extra=None):
        self.job = job
        self.description = description
        self.actor = actor
        self.organization = organization
        self.extra = dict(extra or {})
        self.allowed_ids = []
        self.org_counts = {}
        self.refused = {}          # code -> [entry ids]
        self.refused_later = {}    # refused at read time (policy changed during the job)
        self.audit_row = None

    # -- screening ---------------------------------------------------------------
    def screen(self, credentials):
        """The credentials the policy lets this job read; refusals are kept
        for the audit row and `summary()`."""
        allowed = []
        for credential in credentials:
            decision = decide_server_use(credential, actor=self.actor)
            if decision.allowed:
                allowed.append(credential)
                self.allowed_ids.append(credential.pk)
                org = getattr(credential, 'organization_id', None)
                self.org_counts[org] = self.org_counts.get(org, 0) + 1
            else:
                self.refused.setdefault(decision.code, []).append(credential.pk)
        return allowed

    @property
    def refused_count(self):
        return sum(len(v) for v in self.refused.values()) + sum(len(v) for v in self.refused_later.values())

    # -- the job's audit row -------------------------------------------------------
    def _organization(self):
        if self.organization is not None:
            return self.organization
        orgs = [o for o in self.org_counts if o is not None]
        if len(orgs) == 1 and len(self.org_counts) == 1:
            from core.models import Organization
            return Organization.objects.filter(pk=orgs[0]).first()
        return None

    def begin(self):
        """Write the job's durable audit row. Raises ServerUseAuditError (and
        nothing may be decrypted) when it cannot be written."""
        from audit.guard import require_audit
        from audit.vault_fields import vault_audit_fields
        data = vault_audit_fields(None, None, action='server_use', channel='system', result='allowed',
                                  include_reason=False)
        data.update({
            'job': self.job, 'purpose': 'automated', 'counted': False, 'server_use': True,
            'permitted': len(self.allowed_ids),
            'permitted_ids': self.allowed_ids[:AUDIT_ID_LIMIT],
            'refused': {code: len(ids) for code, ids in sorted(self.refused.items())},
            'refused_ids': {code: ids[:AUDIT_ID_LIMIT] for code, ids in sorted(self.refused.items())},
            'organizations': {str(k): v for k, v in self.org_counts.items()},
        })
        data.update(self.extra)
        single = self.allowed_ids[0] if len(self.allowed_ids) == 1 else None
        try:
            self.audit_row = require_audit(
                'vault_server_use', organization=self._organization(), user=self.actor,
                action='server_use', object_type='password', object_id=single,
                object_repr=self.job[:255], description=self.description[:1000], extra_data=data)
        except Exception as exc:
            logger.error('Vault server use %s refused: its audit record could not be written (%s)',
                         self.job, type(exc).__name__)
            raise ServerUseAuditError('The audit record for this job could not be written, so no '
                                      'credential was read.') from exc
        return self.audit_row

    # -- one read ------------------------------------------------------------------
    def read(self, credential, reader):
        """`reader()` (which decrypts) after deciding again. Raises
        ServerUseRefused (audited as a refusal) when the policy changed since
        screening; any error of `reader` propagates."""
        if self.audit_row is None:
            raise ServerUseAuditError('ServerUse.read() before begin(): nothing is decrypted without '
                                      'the audit row.')
        if credential.pk not in self.allowed_ids:
            raise ServerUseRefused(_deny(CODE_CHANNEL_NOT_ALLOWED, 'Credential was not screened for this job.'))
        decision = decide_server_use(credential, actor=self.actor)
        if not decision.allowed:
            self.refused_later.setdefault(decision.code, []).append(credential.pk)
            audit_denial(_system_request(credential), decision)
            raise ServerUseRefused(decision)
        return reader()

    def summary(self) -> dict:
        refused = {}
        for source in (self.refused, self.refused_later):
            for code, ids in source.items():
                refused[code] = refused.get(code, 0) + len(ids)
        return {'permitted': len(self.allowed_ids), 'refused': refused}


def server_disclose(credential, reader, *, job, description, actor=None, extra=None):
    """Screen, audit and read one credential for an unattended job. Returns
    what `reader()` returns. Raises ServerUseRefused (the refusal is audited)
    or ServerUseAuditError (nothing decrypted)."""
    use = ServerUse(job, description=description, actor=actor,
                    organization=getattr(credential, 'organization', None), extra=extra)
    if not use.screen([credential]):
        decision = decide_server_use(credential, actor=actor)
        if decision.allowed:  # changed in between: refuse this time, the next run decides again
            decision = _deny(CODE_CHANNEL_NOT_ALLOWED, 'Server use could not be confirmed.')
        audit_denial(_system_request(credential), decision)
        raise ServerUseRefused(decision)
    use.begin()
    return use.read(credential, reader)
