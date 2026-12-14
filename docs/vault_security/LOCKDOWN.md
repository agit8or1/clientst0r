# Emergency vault lockdown and console recovery

Roadmap 151.14. Design: [ARCHITECTURE.md §7](ARCHITECTURE.md#7-emergency-lockdown-phase-7).

An emergency lockdown refuses matching vault access on every channel (web, portal, REST/GraphQL API, mobile,
browser extension and server-side jobs) from the next request on every worker, and survives restarts: it is a row in
the database, read through the vault policy generation. A lockdown is lifted **only on the server console** with the
lockdown recovery code. There is no recovery button in the web interface.

## Before the first lockdown: the recovery code

A lockdown cannot be activated until a recovery code exists.

- Web: Vault → Emergency Lockdown → Recovery code (install-wide `vault_security_admin`, password + authenticator
  confirmation, type `NEW CODE`), or console: `manage.py vault_lockdown recovery-code`.
- The code (30 characters, about 150 bits) is shown **once**. Only its Argon2id hash is stored
  (`VaultLockdownRecoveryCode`). It is never logged, audited, cached or put in a URL. Keep it offline, away from the
  server.
- Replacing a code needs the current one. A lost code can be replaced on the console with `--replace-lost`, and only
  while no lockdown is active; while a lockdown is active the code can be replaced only on the console with the
  current code, so nobody can lift a lockdown by setting a new code first.

## Scopes

| Scope | Refuses |
|---|---|
| `install` | every vault action on every channel |
| `customer` | credentials of one customer |
| `user` | every vault action by one user (their personal vault too) |
| `credentials` | the selected credentials |
| `classification` | credentials of one classification |
| `api`, `extension`, `mobile` | that channel only (`api` covers REST and GraphQL) |

## Activation

Web: Vault → Emergency Lockdown. Needs `vault_security_admin` install-wide (install, user, classification and channel
scopes) or at every customer the scope covers (customer, credentials), identity confirmed within 60 seconds, the
typed confirmation `LOCK <scope>` and a reason. Console: `manage.py vault_lockdown activate --scope … --reason …
--confirm-lockdown` (the console keeps working when the audit system is down and logs to `audit.degraded`; the web
refuses to activate without a durable audit row).

In the same transaction, in scope: browser-extension tokens are revoked; pending reveal requests are cancelled and
approved, unused ones expired; vault session stamps are ended (signed-in users must sign in again before using the
vault); a critical security incident is opened. API keys and mobile sign-ins are kept because they serve other
functions, but every vault action through them is refused. After commit: security administrators are e-mailed
(SMTP permitting) and the review list with rotation tasks is built.

## Recovery (console only)

```
python manage.py vault_lockdown status
python manage.py vault_lockdown recover --id N --confirm-recovery      # prompts for the code (not echoed)
python manage.py vault_lockdown recover --id N --confirm-recovery --code-file /root/code.txt
```

The code is never accepted on the command line (process list, shell history). The command refuses to run inside the
web server. A wrong code is audited and refused. Recovery keeps the lockdown row (`recovered_at`), bumps the policy and
session generations again, signs the affected users out of every web session, notes the incident, audits, notifies and
refreshes the review list. **Nothing is restored**: revoked extension tokens, cancelled or expired approvals and ended
sessions stay ended; users sign in again and re-pair extensions.

## Review list and rotation tasks

`manage.py vault_lockdown review --id N` and the lockdown page list every credential in scope disclosed in the 30 days
before activation (and until recovery), with who and when, and create one rotation task per credential (open,
rotated, not needed — the last needs a reason). Rotation at the source system is manual; Clientst0r never changes
third-party passwords. Anything already disclosed, copied, synced to clients or cached cannot be recalled.

## Limits

- On SQLite, writes serialise, so a disclosure committing after the lockdown commit is refused; on MySQL the window is
  the few statements between the in-transaction re-read and the commit (not run here: no MySQL instance).
- `/vault/hp/state/` answers `locked` / `unlocked` for host-proof pages; it is a stub until 151.16 (host-proof vault)
  adds per-credential state and the pages that poll it.
- Recovery is console-only for every scope. The optional UI recovery of narrow scopes by a second administrator
  (ARCHITECTURE §7.4) is not built.
