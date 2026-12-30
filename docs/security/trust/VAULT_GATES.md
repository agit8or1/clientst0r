# Vault gates by surface

Which checks stand in front of a vault value, for every surface that can reach one. Traced from the code from
`vault/disclosure.py`, `vault/policy.py` and `vault/permissions.py` into every caller (v3.17.930, commit
`dd80a263d807504819afb73bc53eea4bc4e93ebe`, plus the changes in the commits of this branch). What recovery needs and
what an administrator of the host or the database can read is in [KEY_RECOVERY.md](KEY_RECOVERY.md).

Standard entries are decrypted **on the server** for an authorised person. This is not a zero-knowledge design. Only
the optional high-security entries are encrypted in the browser.

## The shared path

`vault.policy.decide()` answers one request: who, which entry, which action, which channel. In order: signed-in and
active account → lockdown → customer scope and role permission → high-security refusal on server channels → channel
allowed by the classification → suspension → checked out by someone else → approval → access rules (country, address,
time) → multi-factor → identity confirmation (step-up) → hardware key → reason or ticket. A policy that cannot be
evaluated refuses with 503.

`vault.disclosure.disclose()` then does, in one database transaction: decide again → count the rate limit where the
surface passes one → spend the single-use approval → spend a single-use identity confirmation → write the audit row →
decrypt. If the audit row cannot be written the answer is 503, nothing is decrypted and the approval is kept. If
decryption fails everything is rolled back.

* **Permission** is always checked in the entry's *own* customer (or its parent), not the customer selected on screen.
* **Personal entries** are for their owner only. Superusers and staff are refused.
* **Approval, step-up, access rules, hardware key, reason** apply only where an administrator asked for them (on the
  entry, its classification or a rule). Nothing requires them on a new installation.
* **Refusals** are recorded, at most one row a minute for the same person, entry and reason. A failed write of a
  refusal is reported; the refusal stands.

## Disclosure of a value

"Shared limit" is one counter of 30 reveals an hour for each user across web, extension, REST and portal.

| Surface and operation | Permission and customer | Approval | Single use | Step-up | Audit row before the value | no-store | Throttle |
|---|---|---|---|---|---|---|---|
| Web: reveal password, license key, secure notes | `vault_view_password` at the entry's customer | yes | yes | yes | yes | yes | shared limit |
| Web: copy button | It *is* a reveal: the page requests the value, then writes the clipboard | yes | yes | yes | yes | yes | shared limit |
| Web: copy of a value already shown | None: the browser already holds it. The page reports the copy (count only) for detection | – | – | – | no separate row | – | – |
| Web: one-time code (TOTP) | as reveal | yes | yes | yes | yes | yes | 100/hour, own counter |
| Web: TOTP setup QR code | as reveal (the seed) | yes | yes | yes | yes | yes | 30/hour, own counter |
| Web: attachment of an entry | as reveal, plus file permission | yes | yes | yes | yes | yes | **none** |
| Web: high-security entry | as reveal, and the person must hold a key | yes | yes | yes | yes | yes | 30/hour, own counter; the server delivers ciphertext only |
| Web: My Vault item | owner only | not applicable | step-up only | if a policy asks | yes | yes | **none** for server-encrypted items |
| REST: `POST /reveal/`, `GET ?reveal=true` | as reveal; a key also needs its level and vault `write` scope | session users only; **keys never use an approval** | yes | refused (cannot confirm) | yes, one per field | yes | shared limit |
| REST: `GET /otp/` | as reveal | as above | yes | refused | yes | yes | 100/hour, shared with the extension |
| Mobile API: reveal password | as reveal | yes (bound to the mobile channel) | yes | refused | yes | yes | 30/hour, own counter |
| Browser extension: reveal | `vault_extension_use` and as reveal | yes (extension channel) | yes | refused | yes | yes | shared limit |
| Browser extension: one-time code | as above | yes | yes | refused | yes | yes | 100/hour, shared with REST |
| Browser extension: offline sync | `vault_extension_offline_cache` (off on every built-in role) | entry left out, marked online only | – | entry left out | yes, one per sync | yes | 120/hour; server ciphertext only |
| Customer portal: reveal password | portal user of that customer and the entry's sharing rule | yes (portal channel) | yes | refused | yes | yes | shared limit |
| GraphQL | **cannot** return a value: metadata fields only | – | – | – | – | – | API limits |
| Django admin | **cannot** show a value, add or delete entries | – | – | – | – | – | – |

"Refused" under step-up: the channel has no way to confirm identity, so an entry whose rule asks for it cannot be
opened there at all. The same holds for a hardware key, a reason or a ticket.

## Metadata, sharing, export and server use

| Operation | Permission and customer | Audit | Other gates, and what is missing |
|---|---|---|---|
| Web list and search | `vault_view`, decided for each row | no read row | Values never included. Lockdown hides rows |
| Web entry page | `vault_view` | yes, not durable: the page still opens if the row cannot be written | Access rules apply. No approval needed to see metadata |
| REST, GraphQL, mobile and extension lists | `vault_view` (extension: `vault_extension_use`) | yes, not durable | no-store on REST, mobile and extension answers |
| Share with the customer portal | staff: edit the entry; customer administrator: only entries marked as managed by them | yes, in the same transaction | Lockdown, suspension and classification apply. Sharing itself needs no approval |
| Approval, grant, checkout | approver permission at the entry's customer; never one's own request | yes | Expiry is checked again when the approval is spent; a revoked grant is refused on the next request |
| Break-glass | reveal permission and a written justification of 30 characters | yes, plus an incident and a notification | Refused for high-security entries and where the policy forbids it |
| Bulk export (Settings → Data export) | superuser only | yes, before the file is built | Holds **ciphertext** for passwords and secure notes, and titles, usernames, addresses and plain notes in clear. Personal entries are left out; classification and lockdown are respected. The superuser confirms with password and code, or did so in the last five minutes. No approval |
| Shared links | **cannot** link to a vault entry | – | See Secure Notes below |
| Breach check, one entry (web) | as reveal | yes, before decryption | Needs a valid approval but does not spend it. Nothing is displayed; five characters of a SHA-1 hash leave the server. 30/hour |
| Scheduled breach scan, network configuration backup, password reuse check | no person: `vault.server_use` | one durable row for each job before the first decryption | Lockdown, classification ("server use allowed") and high-security refusal apply. **Approval, step-up and access rules do not apply** to unattended use |
| Webhooks, push, expiry e-mail | – | – | Id, title, type and folder at most. Never a value |
| AI features (OPTIONAL AI) | – | – | Prompt builders cannot decrypt a vault entry (`vault/ai_boundary.py`) |

## Secure Notes are a separate feature

Secure Notes and secure ticket messages are messages, not vault entries. They do not pass `decide()` or `disclose()`.

| Gate | Secure Notes |
|---|---|
| Who | Sender and chosen recipients, or anyone holding the link |
| Password | Optional; ten wrong attempts in 15 minutes for each address, then locked |
| Single use | Optional read-once or view limit, claimed in one database update before the message is shown |
| Expiry | Optional |
| Audit | A link view is recorded in the note's own access list before decryption. A recipient opening a note marks it read. Both also write a row in the audit log before decryption; if that fails, the note stays closed and no view is used |
| no-store | yes |
| Approval, step-up, reveal limit | **none** |

## Tests

| Subject | Tests |
|---|---|
| Permission matrix over channels | `vault/tests_reveal_permissions.py`, `vault/tests_paths_web.py`, `core/tests/test_vault_tenant_isolation.py` |
| Approval expiry, revoked grants, approvals and API keys | `vault/tests_vault_gates.py`, `vault/tests_approvals.py` |
| Single use under concurrency | `vault/tests_reveal_race_117.py`, `vault/tests_s2_verify.py` |
| Audit rows and an unavailable audit table | `vault/tests_vault_gates.py`, `vault/tests_disclosure_security.py`, `vault/tests_s2_verify.py`, `vault/tests_fin_151.py` (attachments) |
| Cache headers | `vault/tests_vault_gates.py`, `vault/tests_disclosure_security.py` |
| No value in lists, exports, webhooks, e-mail, jobs, logs, audit rows | `vault/tests_vault_gates.py`, `vault/tests_s2_verify.py`, `core/tests/test_webhook_events.py`, `vault/tests_server_use.py` |
| No decryption outside the shared path | `vault/tests_no_direct_decrypt.py` |

Not observed: MariaDB row locking for single use (SQLite only here), a physical security key, real mobile and extension
clients, and what a browser, clipboard manager or proxy does with a value it has received.
