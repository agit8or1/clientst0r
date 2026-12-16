# Vault security: administrator guide and runbooks

The password vault's optional security controls (roadmap [Phase 151](ROADMAP.md#phase-151)): what each one does, how
to turn it on safely, and what to do in an emergency. The everyday vault (entries, reveal, My Vault, Secure Notes) is
described in the [Password Vault guide](PASSWORD_VAULT.md). The design, threat model and the full specification are in
[docs/vault_security/](vault_security/REQUIREMENTS.md).

**Nothing here is switched on by an upgrade.** Every install keeps working exactly as before: entries stay encrypted
with the application master key (`APP_MASTER_KEY`), every entry stays Standard, every detection rule only monitors,
hardware keys are off, and nobody holds the new vault security permissions except superusers. You turn each control
on yourself, in the order below.

What it is not: a Standard vault entry is decrypted on the server when an authorised user reveals it, so whoever
controls the server and its keys can decrypt it. The optional [high-security mode](#high-security-client-side-encrypted-entries)
(151.16) encrypts selected entries in the browser instead; it protects stored data, not a server that is compromised
while people use it. No part of this is certified or verified as zero knowledge.

## Contents

- [Who can see and change vault security](#who-can-see-and-change-vault-security)
- [The Vault Security dashboard](#the-vault-security-dashboard)
- [The setup guide and the safe order](#the-setup-guide-and-the-safe-order)
- [The controls](#the-controls)
- [High-security (client-side encrypted) entries](#high-security-client-side-encrypted-entries)
- [Runbook: emergency lockdown](#runbook-emergency-lockdown)
- [Runbook: recovery kit](#runbook-recovery-kit)
- [Runbook: key rotation](#runbook-key-rotation)
- [Upgrade notes](#upgrade-notes)
- [Limitations](#limitations)

## Who can see and change vault security

Two role permissions, both MSP-staff only and off on every role until you grant them (superusers always hold them):

| Permission | Allows |
|---|---|
| Vault security: view (`vault_security_view`) | The Vault Security dashboard, incidents, lockdowns, access review, classifications. Held for every customer, also the setup guide, key rotation, audit integrity and security key settings. |
| Vault security: admin (`vault_security_admin`) | Acting on them: incidents, suspensions, lockdowns, classification policy, detection rules, hardware-key settings, rotation jobs. Every change asks you to confirm your identity and is written to the audit log. |

Granted at one customer, the permissions cover that customer's entries, incidents and lockdowns only; install-wide
settings (keys, audit chain, hardware keys, detection rules) need the permission for every customer. Grant them under
Administration → Roles.

## The Vault Security dashboard

**Knowledge → Password Vault → Vault Security** (`/vault/security/`). One read-only page:

- encryption: legacy mode or root key, the active key id, whether a verified recovery kit covers the current keys,
  whether new entries are written in envelope format;
- stored entries by encryption format (legacy v2 / envelope v3), customer vault and My Vault, counts only;
- classifications (Standard / Sensitive / Privileged / Critical), service credentials, entries requiring approval,
  policy rows;
- pending reveal requests, active grants, checkouts and overdue checkouts;
- open and high-severity incidents, active suspensions, and how many detection rules enforce, monitor or are off;
- active lockdowns by scope, whether a lockdown recovery code is set, open post-lockdown rotation tasks;
- staff without an authenticator app or passkey, hardware-key mode, approved models and registered keys;
- audit chain verification (verified / failed / not checked for 48 hours) and key rotation jobs.

The page shows counts, states, key id labels and dates only: never a credential value, ciphertext, key or key
fingerprint. A figure that cannot be read shows **unknown**, never as fine. Each section links to the page where you
change it. A user who holds the view permission at some customers sees those customers' figures only.

Not on the dashboard yet: a 0–100 vault security score, password health (weak, reused, expired, stale entries) and
filters by customer, technician and date (151.20, remaining).

## The setup guide and the safe order

**Vault Security → Setup guide** (`/vault/security/setup/`, the view permission for every customer). Twelve steps, each
with its current state read from the database, why it matters, and a link to the page or the console command that
makes the change. The guide itself changes nothing: it has no form that saves, performs no key operation, and every
linked change keeps its own confirmation, identity check and audit entry.

Choose a profile to compare your install with a recommendation; steps that differ are marked and their compatibility
warnings shown:

| | Standard | Enhanced | Maximum Security |
|---|---|---|---|
| Root key and verified recovery kit | optional (if present, kit verified) | yes | yes |
| Lockdown recovery code | set | set | set |
| Multi-factor for staff | every account | every account | every account |
| Classifications | review defaults | classify privileged entries | classify privileged; approval by policy |
| Reveal approval | none required | selected entries | privileged and critical |
| Detection rules | monitor | enforce the volume rules | enforce every enforceable rule |
| Incident e-mail | on | on | on |
| Hardware security keys | disabled or optional | optional | enforced by rules |

The order is deliberate: **recovery first** (root key, kit, lockdown code), then who may reveal what, then the
automatic controls that can block people, then verification. Host-proof protection and envelope encryption for new
entries are shown as "not available yet": they are switched on by the migration tooling (151.18) after a recorded
recovery verification, because those are the settings that can lose data if keys are lost.

## The controls

**Root key and recovery kit** (151.3). An optional key file outside the database (`/etc/clientst0r/vault/root.key`,
0600) at the top of the envelope key hierarchy, created and managed only on the server console with
`manage.py vault_keys`. It is never in backups; its encrypted offline **recovery kit** is how you get it back.
Details: [ROOT_KEY.md](vault_security/ROOT_KEY.md).

**Classifications** (151.7). Vault → Vault Classifications. Standard, Sensitive, Privileged and Critical, each with a
default policy (multi-factor, fresh identity confirmation, channels allowed, approval). Install-wide rows can make
fields mandatory; customer rows adjust the rest; an entry can only be made stricter. Lowering a classification needs
the admin permission and identity confirmation. The page refuses a classification nobody could then reveal. Critical
cannot be assigned yet.

**Approvals, grants and checkouts** (151.12). Reveal requests bound to one entry, person, channel and action, spent
once; two-person approval per classification; time-limited grants; exclusive checkout with rotation on check-in;
break-glass that is single use, audited and notified. Vault → Vault Access Review and Vault Offboarding revoke
everything a leaver held in one step.

**Detection and incidents** (151.13). Vault → Vault Security Incidents → Detection rules. Rules for disclosure volume,
many customers in a short time, failed identity confirmations, after-hours Critical access, unrecognised devices and
break-glass. Every rule starts in **monitor** mode (records an incident and notifies). **Enforce** also suspends or
throttles that person's disclosures; it applies to scripts and integrations using the API, extension or mobile app too,
so watch a rule in monitor mode for a while before enforcing it. Suspensions are lifted from the incident page.

**Emergency lockdown** (151.14). Vault → Emergency Lockdown. Refuses matching vault access on every channel at once,
by install, customer, user, entries, classification or channel. Lifted only on the server console with the recovery
code. See the [runbook](#runbook-emergency-lockdown) and [LOCKDOWN.md](vault_security/LOCKDOWN.md).

**Hardware security keys** (151.11). Administration → Security → Security keys. Off by default. Approve key models,
let users register keys, then add rules requiring an approved key for some entries. Sign-in, passkeys and
authenticator codes are unchanged. The page refuses a mode or rule that would lock every vault security administrator
out; a lost key gets a short exemption approved by a second administrator.

**Audit chain** (151.8). Administration → Users & Access → Audit integrity. Audit entries are sealed into a
tamper-evident chain (with the root key's audit key once it exists) and verified daily by the scheduler; the page
shows the last check and the first broken entry, with Verify now.

**Key rotation** (151.10). Vault → Vault Key Rotation. Resumable jobs that re-wrap or re-encrypt under new keys, with
progress, pause and resume. See the [runbook](#runbook-key-rotation).

**AI boundary** (151.15, OPTIONAL AI). When AI features are on (`psa_ai_enabled`), no prompt, evidence document or job
payload may carry a vault entry or its ciphertext, and vault entries are never decrypted to build or scrub a prompt.

## High-security (client-side encrypted) entries

Roadmap 151.16 / 151.17 / 151.19. Optional, off until people use it; Standard entries are not affected.

**Standard vs high-security.** A Standard entry is encrypted on the server (envelope encryption) and the server
decrypts it for reveals, the browser extension, the mobile app, the REST API, exports, breach checks and integrations.
A **high-security** entry is encrypted **in the browser** with keys the server never sees; the server stores only
ciphertext and wrapped keys. It is marked with a shield badge in lists and on the entry. Every server-side path refuses
it with `client_side_protected` (one check in the central vault policy, plus the readers themselves): no server reveal,
TOTP code, QR code, REST or GraphQL reveal, mobile reveal, browser-extension reveal, autofill or sync, export, breach
scan, network-configuration collector, integration or AI use. It can be opened only in the web app, by people who hold
a key to it, after the usual vault checks (customer permission, lockdown, suspension, classification, approvals, step-up
and a durable audit row for every opening).

**What it protects, and what it does not.** It protects against theft of the database or of backups and against
routine server administration (a superuser, a database administrator, someone with the root key file): none of them can
decrypt the entries. It does **not** protect against a compromised server *while people use it*: whoever controls the
server can send the page modified JavaScript that captures a passphrase at the next unlock. It does not protect against
malware or a malicious extension in the user's browser, which can read whatever is decrypted there. Content-Security-
Policy, locally served scripts with Subresource Integrity, and no third-party code raise the bar; they cannot stop the
origin itself from serving bad code.

**Your vault key** (Password Vault → My vault key). Each user creates a key pair in the browser (ECDH P-256). The
private key is wrapped with a key derived from a **vault passphrase** (PBKDF2-SHA256, 600 000 iterations, AES-256-GCM);
the passphrase is never sent. Use 14 or more characters and not your sign-in password. Unlocking happens per page; the
page forgets the key after 5 minutes without activity or when the server reports a lockdown.

**Protecting an entry.** On an entry, *High-security mode*: the browser reads the current values once through the
normal audited reveal, encrypts them with a new random item key (AES-256-GCM, bound to the customer, the entry and the
key version), wraps the item key for each chosen person (ECIES: ephemeral ECDH P-256, HKDF-SHA256, AES-256-GCM), stores
it, fetches it back and checks that it decrypts. Only then does the server delete its readable copy (password, secure
notes, TOTP seed, license key, and any kept migration copies) in one transaction. *Add high-security entry* on the vault
list creates one encrypted from the start, so the server never sees it at all. Backups made before protection still
hold the old server-readable values: change the secret at its source if that matters.

**Metadata** (151.17). When protecting or creating an entry you choose which of notes, username and URL move into the
ciphertext (notes by default). Those fields are then stored blank, are not searchable and are not shown in lists. The
title stays in clear (lists need it). `manage.py vault_crypto_report` counts, per field, how many entries keep metadata
in clear and how many legacy TOTP seeds are unencrypted (counts only, never values); `manage.py vault_fix_plaintext_totp
--apply` encrypts those legacy seeds (dry run without `--apply`, audited per entry).

**Sharing, removal and re-keying** (151.19). The *Access* section of an open entry lists people who have a vault key and
may see this customer's passwords, with their key fingerprints; compare fingerprints in person or by phone before giving
access. Giving access wraps the item key for that person in your browser. Removing someone stops the server delivering
their key at once (the record of who had access stays) and flags the entry: **re-key** it (a new item key, re-encrypted
and wrapped for the remaining people) and change the secret at its source, because they may have seen it.

**Approval-gated high-security entries.** When a high-security entry also needs approval (the per-entry *requires
approval* flag, or a classification or credential policy with approval or two-person approval), opening it needs an
approved request for **Open high-security entry** (action `hp_fetch`, web only): on the entry page, *Access → Request
approval*. The approval is decided like every other vault approval — by people other than the requester (self-approval
is refused in the approval service itself, and an approver with the requester's e-mail address counts as the
requester), two different people when the policy asks for two — and is bound to that entry, that person, that customer,
the web channel and `hp_fetch`. A one-disclosure approval is spent by the first fetch of the ciphertext with one
conditional database update, so two simultaneous fetches cannot both use it (the second gets `approval_already_used`);
it expires with the policy's approval lifetime. The durable audit row naming the spent approval is written in the same
transaction before the ciphertext is read; if it cannot be written nothing is delivered and the approval is not spent.
The browser then decrypts as for any other high-security entry, so the approval is authorisation only: the requester
must also hold a key to the entry (someone who holds one shares it). Requests that could never be used are refused: a
server-side reveal of a high-security entry, `hp_fetch` of a Standard entry, another channel. Break-glass cannot open a
high-security entry (it is refused, because it is a self-approval).

**Opening is a POST, and it is rate limited** (117.141, 117.143). Fetching the ciphertext spends an approval, writes the
disclosure audit row and feeds suspicious-access detection, so it is a CSRF-checked POST: a GET is refused with 405 and
spends nothing, and a cross-site link cannot open an entry for a signed-in user. Each user may open at most **30
high-security entries per hour** — the same hard limit, per user, as the server-side reveal of Standard entries, kept on a
separate counter so neither limit uses up the other. Only openings the vault policy allows count (the check runs after
the permission, approval and step-up checks and before the approval is spent); a refused attempt discloses nothing,
spends nothing, is already audited as a refusal and counted by detection, and counting it would let someone lock
themselves out without opening anything. An opening that was counted and then fails (audit outage, approval spent by a
simultaneous request) still counts. Past the limit the answer is 429 `rate_limited` with a message the page shows;
nothing is delivered, no approval is spent and an audit row (`hp_fetch_rate_limited`) records the refusal. The counter
is a fixed one-hour window per user, kept in the rate-limit cache.

**Recovery** (151.19, optional). Vault Security → High-security recovery. An install-wide vault security administrator
with a confirmed identity generates a **recovery key** in the browser; its private half is downloaded once as a file
protected by a passphrase they choose and is never stored on the server. Each user then decides on their key page
whether to seal a copy of their key to it (nobody can do this for them). If a user who opted in forgets their
passphrase, a *second* administrator opens the recovery file in the browser, resets that user's key under a one-time
passphrase shown once, and hands it over in person; the user must choose a new passphrase at the next unlock. Every step
is audited. Whoever holds the recovery file and its passphrase can open the high-security entries of everyone who opted
in: keep the file and its passphrase offline and apart.

**Without recovery, a forgotten passphrase means data loss.** If no recovery key exists, or the user did not opt in,
nobody — no administrator, no superuser, not the vendor — can decrypt that user's high-security entries; they are lost
unless another person also holds a key to them. Share critical entries with at least two people.

**Not yet.** My Vault (personal notes) items cannot be high-security; the browser extension and mobile app cannot open
high-security entries (they are refused); break-glass cannot open a high-security entry (ask for an approval instead);
user key-pair rotation re-wrapping every held item is not automated; organisational M-of-N recovery (split
recovery key) and fingerprint pinning with key-change warnings are not built; these pages have not been run in an
automated browser yet (151.23).

## Runbook: emergency lockdown

Use it when you suspect a technician account, a browser extension, an API key or a customer's entries are being
misused.

1. **Before you need it:** set the recovery code (Vault → Emergency Lockdown → Recovery code, or
   `python manage.py vault_lockdown recovery-code`). It is shown once; store it offline, away from the server.
2. **Activate:** Vault → Emergency Lockdown, choose the narrowest scope that covers the problem, give a reason,
   confirm your identity and type the confirmation phrase. Console alternative:
   `python manage.py vault_lockdown activate --scope customer --org ID --reason "..." --confirm-lockdown`.
   In the same moment extension tokens in scope are revoked, pending approvals cancelled, vault sessions ended and a
   critical incident opened; security administrators are e-mailed.
3. **Investigate:** the lockdown page and `python manage.py vault_lockdown review --id N` list every entry in scope
   revealed in the 30 days before, with who and when, and create one rotation task per entry. Change those passwords
   at the source systems and mark each task rotated or not needed (with a reason). Clientst0r never changes
   third-party passwords itself.
4. **Lift (console only):** `python manage.py vault_lockdown status`, then
   `python manage.py vault_lockdown recover --id N --confirm-recovery` (prompts for the code; or `--code-file`).
   Nothing is restored: users sign in again and re-pair extensions.

Lost the code? Replace it on the console with `vault_lockdown recovery-code --replace-lost`, only while no lockdown
is active.

## Runbook: recovery kit

Do this right after creating the root key, after every root key rotation, and whenever the dashboard says the kit is
outdated or never verified.

1. On the server, as the application user:
   `python manage.py vault_keys export-recovery-kit --out /root/vault-kit-YYYYMMDD.json`
   (asks twice for a passphrase of 16+ characters).
2. Verify it straight away: `python manage.py vault_keys verify-recovery-kit /root/vault-kit-YYYYMMDD.json`. The
   verification is recorded; the dashboard and the setup guide then show the kit as current.
3. Move the kit off the server to offline storage, and keep the passphrase somewhere else. Delete the copy on the
   server.
4. **Restoring** on a rebuilt server (after restoring the database backup):
   `python manage.py vault_keys restore-kit KIT_FILE`, then `python manage.py vault_keys status`. It refuses a kit
   that does not match the keys the database recorded.

Without the key file and without a kit, entries encrypted under the root key cannot be recovered. Entries still in
legacy format depend only on `APP_MASTER_KEY`, as before.

Test a backup together with the kit before you need it: `python manage.py vault_migrate restore-test --backup FILE
--kit KIT_FILE` restores the backup into a temporary database with the root key opened from the kit and reads every
vault value back, without touching the live install. What losing each key means, and the full disaster procedure:
[vault_security/RECOVERY.md](vault_security/RECOVERY.md).

## Runbook: key rotation

1. Check the dashboard: the root key is ready and a verified kit covers it; no job is failed.
2. **Root key:** `python manage.py vault_keys rotate-root` (dry run), then `--apply`. Export and verify a **new**
   recovery kit (above) before anything else; the re-wrap job it creates starts only once a verified kit covers the
   new key. Start it on Vault → Vault Key Rotation (identity confirmation) or with `vault_keys run-job ID`.
3. **One customer's key:** Vault → Vault Key Rotation → customer job, or
   `python manage.py vault_keys rotate-customer --org ID --apply`.
4. **One entry:** `python manage.py vault_keys rotate-credential RECORD_UUID --apply`.
5. Started jobs advance every minute through the scheduler task **Vault Key Rotation Jobs**; pause and resume from the
   page. Failed items keep their old encryption and stay readable; resuming retries them.
6. Keys are never deleted. Once a verified job shows nothing uses an old key, `vault_keys retire` marks it retired.

The legacy `python manage.py rotate_encryption_key` (application master key) is unchanged and skips envelope-format
values.

## Upgrade notes

- Upgrading to v3.17.902 or later adds the vault security tables and permissions. No entry is re-encrypted,
  reclassified or migrated, no key file is created and no rule enforces anything. Nothing needs doing after the
  upgrade.
- The new permissions are off on every role. Grant Vault security: view (and admin, for those who act) to the people
  who should see the dashboard.
- Backups: the root key file is excluded from `manage.py backup`, off-host backups and pre-upgrade snapshots. If you
  create one, keep its verified recovery kit with your disaster-recovery material; restoring a database backup on a new
  server also needs the kit.
- Docker: mount the root key as a Compose secret (see [ROOT_KEY.md](vault_security/ROOT_KEY.md#docker)).

## Limitations

- Standard entries are decrypted on the server. High-security entries (151.16) are not, but they do not protect against
  a compromised server serving modified page code, or a compromised browser; see
  [High-security entries](#high-security-client-side-encrypted-entries) for what is not built yet.
- Envelope encryption for new entries and the migration of existing entries are not switchable from the product yet
  (151.18); the format counts on the dashboard show where an install stands.
- Not exercised here: MySQL locking, physical USB/NFC security keys, platform-authenticator attestation, Safari and
  Firefox (151.23).
- Detection does not yet step up unrecognised devices (it notifies) and has no rapid-copy or policy-change monitors.
- Anything already revealed, copied, synced or cached cannot be recalled by a lockdown.
