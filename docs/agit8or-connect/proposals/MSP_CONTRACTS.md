# Proposed MSP contracts for the Agit8or Connect hub

**Status: proposal. Nothing here is implemented, negotiated or shipped, and none of it is advertised (not implemented, not advertised).** None of these contracts exist in
the vendored catalog (0.4.0, `docs/agit8or-connect/kit/catalog/`) or in the upstream repository. Clientst0r does not
advertise any of them in its discovery document and will not until the upstream contracts are accepted, versioned and
released, and a host release implements and tests them. Roadmap item 79.75 tracks this and stays planned.

Draft schemas (JSON Schema draft 2020-12, `additionalProperties: false`, patterns and limits in the style of the catalog
schemas under `catalog/schemas/profiles/msp/`) are in [`schemas/`](schemas/):

| Contract | Draft schema |
|---|---|
| `msp-company/1` | [`msp.company-1.schema.json`](schemas/msp.company-1.schema.json) |
| `msp-site/1` | [`msp.site-1.schema.json`](schemas/msp.site-1.schema.json) |
| `msp-contact/1` | [`msp.contact-1.schema.json`](schemas/msp.contact-1.schema.json) |
| `msp-asset/1` | [`msp.asset-1.schema.json`](schemas/msp.asset-1.schema.json) |
| `msp-endpoint-inventory/1` | [`msp.endpoint-inventory-1.schema.json`](schemas/msp.endpoint-inventory-1.schema.json) |
| `msp-backup-inventory/1` | [`msp.backup-inventory-1.schema.json`](schemas/msp.backup-inventory-1.schema.json) |
| `msp-ticket-sync/1` | [`msp.ticket-sync-1.schema.json`](schemas/msp.ticket-sync-1.schema.json) |

The draft schemas are design material for an upstream pull request. They are not loaded by any host code and have not
been through the upstream fixtures and conformance suites.

## 1. How a new contract must be proposed upstream

From upstream `CONTRIBUTING.md`, `docs/PROTOCOL.md` section 18 and `docs/catalog/REGISTRATION.md` (commit 34da998):

- Additive changes go into a **new, negotiated extension**; nothing in an existing major version changes bytes or
  meaning. Each contract below is its own extension (`{"msp-company": 1}` ... in discovery `extensions`), used on a
  connection only when both installations advertised it at pairing and each side stored it. A peer that does not know
  the name ignores it.
- A pair/hub profile is one file `catalog/integration-profiles/<name>-<version>.json` (events with sender, receiver,
  `data_schema`, `optional`, `status`), its schemas in `catalog/schemas/profiles/`, valid and invalid fixtures in
  `catalog/examples/`, and a normative document under `docs/profiles/`, modelled on `OPNMGR_CLIENTST0R_1.md`.
  A profile adds no protocol: it uses the core event envelope, signature, `events:publish`, tenant grants,
  suspension, revocation and the kill switch.
- Regenerate with `tools/build_catalog.py --write-manifest <next catalog version>` and check with `--check`; add a
  CHANGELOG "Unreleased" entry. Anything that adds a scope, event or profile is listed by `capability_expansions()`
  and needs evidence in the PR. Status starts at `planned`.
- The three SDKs (Python, TypeScript, PHP) move together and pass the shared vectors.
- Naming: extension `msp-company` (pattern `^[a-z0-9-]{1,40}$`), data schema id `msp.company-1` (pattern
  `^[a-z0-9.-]{1,60}$`) with `const` `msp.company/1` in the body, event type `msp.company.snapshot` (pattern
  `^[a-z0-9]+(\.[a-z0-9_]+){1,4}$`).

This repository must not edit the upstream repository. This document and the schemas are the input to an upstream issue
or pull request opened by the owner.

## 2. Gaps between the requested data and catalog 0.4.0

| Requested | What 0.4.0 carries | Gap |
|---|---|---|
| Company code, phone, email, address, websites, status | `customer-directory/1`: `id` and `label` (name) only | Everything except the name |
| Sites | Nothing (`opnmgr.firewall.inventory` has a `site-3` style id only inside a firewall record) | Whole contract |
| Business contacts | Nothing; the customer directory explicitly carries "no secrets or contacts" | Whole contract and a separate grant |
| Asset identifiers, description, ownership, device-to-customer | `asset_id` strings in alerts and health; `msp.ticket/1` has `incident_id` and `ticket_id`; tenant grants map customers | No asset record at all |
| OS, hardware, software, disk, AV/EDR, patch compliance, pending reboot, warranty | `rem0te.device.health/1`: `state` is only `online`, `offline`, `unknown`; `rem0te.alert/1` conditions are only `device_offline` and `patch_overdue` | Everything except online state; no last check-in time, no patch counts, no AV/EDR, no disks, no inventory |
| Backup inventory: protected devices, recovery points, storage, server health, file and image status, last success, age, verified restore | `st0r.backup.health/1`: `state` is only `current`, `overdue`, `failed`, `unknown`; `st0r.alert/1` is alerts only | No recovery points, storage, server health, last-success time, file versus image split or restore verification; the separate native St0r-to-rem0te feed is a different one-way v1 push and is outside the hub |
| Ticket synchronization | `msp.ticket/1`: `incident_id`, `ticket_id`, `state` in `open`, `acknowledged`, `resolved`, `closed` | No priority, title, contact, asset, assignee label, timestamps or SLA state; no `in_progress` or `waiting` |
| Customer link UI parity in peers | Peers advertise nothing for `customer-directory` yet in the catalog | Out of scope here; see roadmap 79.70 to 79.72 |

Existing profiles are unaffected. These contracts add types beside them; a peer that only has 0.4.0 keeps working.

## 3. Rules common to every contract

**Identity and authorization.** As in `docs/profiles/OPNMGR_CLIENTST0R_1.md` section 3: the envelope `tenant` is the
sender's own customer id and is resolved by the receiver only through its active grant for the connection. No ids in
`data` choose, create or authorize a customer. A company, site or contact snapshot cannot create a company on the
receiver: companies are only created through the reviewed `customer-directory/1` import, then linked. A snapshot for
an unlinked or ungranted company is refused (`tenant_not_granted`).

**Scopes.** Every contract uses `events:publish` with an explicit per-direction event list, as today. Two new scopes
are proposed, both approved per connection and per customer by an administrator on the receiving and sending side, off
by default, never implied by any other scope: `contacts:read` (required for `msp.contact.snapshot`; personal business
contact data) and `software:read` (required for the installed-software list in the endpoint inventory). `customers:discover`
still grants no data access. Scope names must match `^[a-z_]{1,40}:[a-z_]{1,40}$`.

**Revision and subject.** Every snapshot has `revision` (1 to 2^53-1) and `observed_at`. One revision sequence per
subject and schema, across event types, exactly as in `HOST_SYNC.md`. Receivers apply only newer revisions, treat equal
revision with different data as a conflict for review, and treat duplicate, stale and unchanged as no-ops. Snapshots are
full replacements of the object, not patches; fields absent from a snapshot are unknown, never "empty".

**Subject keys and `agit8or_connect.sync.prepare`.** Upstream `prepare` takes the subject from
`incident_id or device_id or asset_id or firewall.id` and builds the cursor key from owner, connection, peer, both
tenants, profile, schema and that id. Consequences:

| Contract | Subject field | Works with today's `prepare`? |
|---|---|---|
| `msp-ticket-sync/1` | `incident_id` | Yes |
| `msp-endpoint-inventory/1` | `device_id` | Yes. If `asset_id` is also present it is a reference only; `device_id` wins in the lookup |
| `msp-backup-inventory/1` | `asset_id` | Yes (protected device or the backup server) |
| `msp-asset/1` | `asset_id` | Yes, provided the record never carries `device_id` (it uses `linked_device_id`) |
| `msp-company/1` | `company_id` | **No: needs extending** |
| `msp-site/1` | `site_id` | **No: needs extending** |
| `msp-contact/1` | `contact_id` | **No: needs extending** |

Required upstream change to `prepare` in all three SDKs: stop hard-coding the field list. Let each data schema declare its
subject (for example an `x-subject` annotation naming one required top-level string, or `subject` in the integration
profile event entry) and read it from the catalog. The subject key stays scoped by schema id, so identical ids in
different schemas never collide. Until then `company_id`, `site_id` and `contact_id` events would be rejected with
`invalid subject or revision`.

**Deletion, merge and deactivation are never propagated automatically.** There is no delete event and no merge event in
any contract. `status: inactive` (or `retired`, `suspended`) is information the receiver shows for review; it does not
deactivate, delete, merge, archive, unlink or re-assign anything on the receiver, and an absent object (no snapshot, a
shorter list, a missing record in a reconciliation) is never treated as a deletion, recovery or health. Merging two
companies, sites, contacts or assets is a local administrator decision on each side and is never sent. Disabling or
removing a connection never deletes local data.

**Name and field authority.** Each field has one authority per link, defaulting to the hub for company, site, contact
and ticket data and to the peer for endpoint, backup and device-derived asset data. A receiver never writes back a value
it received (no bouncing); the envelope `origin` and `hops` guard still applies. Conflicting local edits are shown for a
decision, as the customer directory does today.

**Never synchronized** (no field exists, and a sender must not tunnel them through free-text fields): passwords and
password hashes; the vault and any secret, secure note or recovery code; private keys, API keys and tokens, session
cookies, certificates' private halves; multi-factor secrets and recovery codes; backup encryption credentials,
repository passwords and decryption keys; firewall configuration contents, VPN keys, pre-shared keys and rule sets;
billing, pricing, invoices, contracts and payment data; private technician notes, customer correspondence and
attachments; file names and file paths inside backups; logged-in user names and IP addresses of endpoints; remote
control or execution requests. All messages are informational. No status change authorizes remote execution, backup,
restore, firewall edits or automatic ticket closure, and a received snapshot never triggers an action on the receiver.

**Data minimization.** Unknown is omitted or an explicit `unknown` enum value; it is never `null`, `0` or `healthy`.
Senders validate strictly before sending; receivers validate, drop unknown members, then record the event id. Free text is
limited by length and excludes control characters. Send rate: on change plus a daily reconciliation snapshot; endpoint
and backup snapshots at most once per object per 5 minutes unless state changes. An event stays below the upstream
event body limit (1 MiB in the reference webhook layer; the 500-entry software list must be re-measured against it before
the contract is frozen).

**Topology.** Clientst0r is the hub; rem0te, OPNMGR and St0r each connect directly to it with their own keys and
approvals. Spokes never forward to each other (`hops` must be 0).

## 4. Contracts

Senders and receivers below refer to the hub topology. "Optional" means the receiver must list the type in its accepted
events and the sender must hold `events:publish` for it; each type is separately opt-in on both sides.

### 4.1 `msp-company/1`

- **Purpose.** Business details of a customer company that is already linked through `customer-directory/1`.
- **Event type.** `msp.company.snapshot`, data schema `msp.company-1`.
- **Roles.** Clientst0r sends to rem0te, OPNMGR and St0r (hub authoritative by default). A spoke may send to Clientst0r
  for a link whose name authority is the peer; it can only update an already linked company, never create one.
- **Fields.** Required: `schema`, `revision`, `observed_at`, `company_id` (sender's id), `name`, `status`
  (`active`, `inactive`, `prospect`, `suspended`). Optional: `code` (short business code), `legal_name`, `phone`,
  `email` (a general business mailbox, not a person), `address` (country required), `websites` (up to 5 HTTPS URLs),
  `timezone`.
- **PII classification.** Business identifiers and business contact data; low sensitivity but not public. No personal
  data belongs here: personal mailboxes and phone numbers of individuals use `msp-contact/1`.
- **Scopes.** `events:publish` plus the customer's tenant grant.

### 4.2 `msp-site/1`

- **Purpose.** Locations of a company.
- **Event type.** `msp.site.snapshot`, schema `msp.site-1`.
- **Roles.** Clientst0r to rem0te, OPNMGR and St0r; spokes to Clientst0r only for linked companies and only when the
  receiver has accepted the type. A site refers to its company with `company_id`; the receiver resolves it through the
  link, and a site whose company is not linked is refused.
- **Fields.** Required: `site_id`, `company_id`, `name`, `status` (`active`, `inactive`). Optional: `is_primary`,
  `phone`, `address`, `timezone`.
- **PII classification.** Business address and phone; low sensitivity.
- **Scopes.** `events:publish`.

### 4.3 `msp-contact/1`

- **Purpose.** Business contacts (people at the customer) so peers can show who raised or owns an item.
- **Event type.** `msp.contact.snapshot`, schema `msp.contact-1`.
- **Roles.** Clientst0r to rem0te, OPNMGR and St0r. Spokes do not send contacts to the hub in /1.
- **Fields.** Required: `contact_id`, `company_id`, `display_name`, `status`. Optional: `site_id`, `job_title`,
  `business_email`, `business_phone`, `business_mobile`, `roles` (`primary`, `billing`, `technical`, `executive`,
  `authorized_requester`, `other`).
- **PII classification.** Personal data of individuals (name, work email and phone). Business contacts only: no home
  address, personal email or phone, date of birth, photo, notes, password, security question, multi-factor data or any
  other personal secret, and no field for them.
- **Scopes.** `events:publish` plus the separate `contacts:read` grant, approved per connection and per customer and
  recorded in the audit trail. Without it a sender sends nothing and a receiver refuses the type. Revoking the grant
  stops sending; the receiver keeps what it already has until an administrator removes it, and nothing is deleted
  automatically.
- **Retention.** A receiver must be able to list, export and remove synchronized contacts per customer for privacy
  requests.

### 4.4 `msp-asset/1`

- **Purpose.** Asset identity and ownership, the bridge from a device in an RMM or a firewall in OPNMGR to a customer
  asset record.
- **Event type.** `msp.asset.snapshot`, schema `msp.asset-1`.
- **Roles.** rem0te and OPNMGR send to Clientst0r (devices and firewalls they manage). Clientst0r may send ownership
  and description to a spoke that accepted the type. St0r sends its protected device as an asset only through
  `msp-backup-inventory/1`.
- **Fields.** Required: `asset_id`, `company_id`, `name`, `asset_type` (`workstation`, `laptop`, `server`,
  `virtual_machine`, `network_device`, `firewall`, `printer`, `storage`, `mobile`, `peripheral`, `software_license`,
  `other`), `status` (`active`, `inactive`, `in_stock`, `retired`, `lost`). Optional: `site_id`, `hostname`,
  `description`, `manufacturer`, `model`, `serial_number`, `asset_tag`, `ownership` (`customer_owned`, `msp_owned`,
  `leased`, `unknown`), `assigned_contact_id` (reference to a synchronized contact), `linked_device_id` (the endpoint
  `device_id`), `purchase_date`, `warranty_expires_on`.
- **Device-to-customer.** The mapping is made by an administrator from the connection's tenant grant and an explicit
  asset link on the receiver (by `asset_id` within the connection and tenant). It is never inferred from a hostname or
  asset name, and a serial number is a hint for a suggestion only.
- **PII classification.** Business and identifying data (serial numbers, tags); `assigned_contact_id` points to personal
  data held under `contacts:read` and is dropped by a receiver that did not negotiate that grant.
- **Scopes.** `events:publish`.

### 4.5 `msp-endpoint-inventory/1`

- **Purpose.** Device health and inventory beyond online or offline.
- **Event type.** `msp.endpoint.inventory`, schema `msp.endpoint-inventory-1`.
- **Roles.** rem0te to Clientst0r only. Optional per-device; a receiver never infers a missing section.
- **Fields.** Required: `device_id`, `online_state` (`online`, `offline`, `unknown`). Optional: `asset_id` (reference),
  `hostname`, `last_checkin_at`, `last_boot_at`, `os` (family, name, version, build, `supported`), `hardware`
  (manufacturer, model, serial number, CPU model and cores, memory), `disks` (up to 32: id, total, free, `encryption`,
  `smart`), `pending_reboot` (`yes`, `no`, `unknown`), `patch` (`compliant`, `pending`, `overdue`, `unknown`; counts,
  last scan, oldest pending), `antivirus` and `edr` (`healthy`, `degraded`, `disabled`, `not_installed`, `unknown`;
  product, definitions current, last scan), `warranty` (`in_warranty`, `expiring`, `expired`, `unknown`; expiry date),
  `software` (up to 500 entries: name, version, publisher) and `software_truncated`.
- **Stale data.** A receiver shows `observed_at` and `last_checkin_at` and treats an old snapshot as stale, never as
  current or healthy. Online state is not updated from silence.
- **PII classification.** Device and configuration data; low. The installed-software list can reveal business
  activities and is sent only with the separate `software:read` approval for that customer. No user names, IP or MAC
  addresses, process lists, file contents, screenshots or event logs.
- **Scopes.** `events:publish`; `software:read` for `software`.

### 4.6 `msp-backup-inventory/1`

- **Purpose.** What is protected, how recent it is and how healthy the backup server is.
- **Event type.** `msp.backup.inventory`, schema `msp.backup-inventory-1`.
- **Roles.** St0r to Clientst0r only.
- **Fields.** Required: `asset_id`, `kind` (`device` or `server`). Device: `name`, `linked_device_id`, `file_backup`
  and `image_backup` (each `state` of `current`, `overdue`, `failed`, `never_run`, `unknown`; `last_success_at`,
  `last_attempt_at`, `age_seconds`, `recovery_point_count`), `recent_points` (newest 50: id, `file` or `image`,
  created time, size, `restorable`), `storage` (used, quota, total bytes). Server (`kind: server`, `server` required,
  forbidden for `device`): `state` (`healthy`, `degraded`, `down`, `unknown`), last seen, free and total bytes,
  client count, version.
- **Verified restore.** `verified_restore` (verified time, method `test_restore`, `boot_test` or `checksum_compare`,
  point id) is present only when a restore was actually verified. Its absence means "not verified". A completed backup
  or a restorable flag is never presented as a verified restore.
- **Never sent.** Backup encryption or repository credentials, keys, file names and paths, backed-up content, per-user
  data.
- **PII classification.** Operational data; low. Backup names can carry device names, so the same escaping rules as
  other free text apply.
- **Scopes.** `events:publish`.

### 4.7 `msp-ticket-sync/1`

- **Purpose.** Ticket status and context returned to the originating application, richer than `msp.ticket/1`.
- **Event type.** `msp.ticket.sync`, schema `msp.ticket-sync-1`.
- **Roles.** Clientst0r to rem0te, OPNMGR and St0r, only for incidents received over the same connection and customer
  (correlated by `incident_id`). Peers do not create or change tickets through this contract; a ticket opened in a peer
  keeps using alert events.
- **Fields.** Required: `incident_id`, `ticket_id`, `state` (`open`, `acknowledged`, `in_progress`, `waiting`,
  `resolved`, `closed`). Optional: `priority`, `title` (public-safe), `contact_id`, `asset_id`, `assignee_label`
  (display name, only when the grant allows), `created_at`, `updated_at`, `due_at`, `resolved_at`, `sla_state`.
- **Rules.** Ticket state is not health: a resolved ticket never marks a device online or resolves an incident in the
  peer. No comments, attachments or private notes in /1. Responses are generated from local state, never relayed from a
  remote envelope. `msp.ticket/1` stays valid; both may be advertised and the highest common version of each wins.
- **PII classification.** Titles can contain personal data; senders keep them to what the customer may see.
- **Scopes.** `events:publish`.

## 5. Negotiation, rollout and versioning

- Each contract is an independent extension and profile; hosts advertise only what they implement, and each event type
  is separately approved on both sides. Nothing is enabled on upgrade.
- Optional members may later be added to a `/1` schema (a receiver drops what it does not know, a sender sends a new
  member only to peers whose catalog declares it). Removing or re-defining a member needs `/2`; both may be advertised
  during a transition.
- Suggested order for upstream: `msp-company/1` and `msp-site/1` (with the `prepare` subject change), then
  `msp-asset/1`, `msp-ticket-sync/1`, `msp-endpoint-inventory/1`, `msp-backup-inventory/1`, and `msp-contact/1` last
  with its own grant and privacy review.

## 6. Upstream changes required (summary)

1. New catalog entries: seven integration profiles, their data schemas, valid and invalid fixtures and profile
   documents; next catalog version with regenerated manifest; applications' `connect.profiles` entries as `planned`.
2. New scopes `contacts:read` and `software:read` in the application catalog entries (`planned`).
3. `sync.prepare` in the Python, TypeScript and PHP SDKs: subject taken from a schema-declared field, adding
   `company_id`, `site_id` and `contact_id`; vectors for each.
4. Shared vectors and conformance tests for the new events, including the "contact without `contacts:read`" and
   "software without `software:read`" refusals, `verified_restore` absence, and no deletion on absence.
5. A statement in the profile documents that no contract carries delete or merge, and that status values are
   informational.

## 7. Clientst0r work after acceptance (not started)

Advertise the contracts, receivers with unique link keys per connection, tenant and subject, the `contacts:read` and
`software:read` approvals in the connection permission page, review screens for conflicts, retention tooling for
contacts, tests, and the roadmap and feature-inventory updates. Until then none of this exists in Clientst0r.
