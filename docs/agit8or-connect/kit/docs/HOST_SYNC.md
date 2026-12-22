# Connecting multiple installations

Start from a clean checkout pinned to a reviewed commit. Install the Python build dependencies in a virtual environment.
Use one of clientst0r, rem0te, opnmgr or st0r as the app. The output directory must be new.

```sh
python -m pip install --require-hashes -r requirements/ci.txt
python tools/host_kit.py --app clientst0r --output ../clientst0r-kit
```

The offline export includes SDK source, license, catalog, examples, SQL tables, checksums and a disabled
host.json with candidate inbound and outbound routes. Keep the source commit and catalog digest in host
version control. The checksums detect local changes. They cannot establish trust in an unknown download.
Use the reviewed catalog digest as a separate trust anchor at startup. Build TypeScript source in the host
build or from a separate source tree with Node 22.18+. Do not rely on stripping types inside node_modules.
Keep host-specific adapters outside the vendor tree. No kit contains an installation identity or grants.

## Admin experience

1. In Connected Applications choose Add, enter the approved peer HTTPS base and review discovery.
   Enforce destination policy, DNS/IP pinning and certificate and hostname checks on every outbound request.
   For private addresses require explicit administrator approval. Do not follow redirects to alternate origins.
2. Offer [Quick Connect](QUICK_CONNECT_SPECIFICATION.md) when negotiated, otherwise offer the invitation
   code flow explicitly. Require authenticated administrators and step-up on both sides, show each identity
   and compare the short authentication strings independently. Confirm each customer mapping and the
   inbound and outbound events separately. Never select every tenant or grant every event by default.
3. Save the shared extensions from identity-checked discovery on both sides. Intersect candidate routes
   with implemented handlers, destination advertisements, approved event lists and current tenant grants.
   Test both directions with synthetic data. Display the last successful receipt, backlog, conflicts,
   last error and a pause/revoke control per connection. Scope every record by operator and connection.
4. Use ClientSt0r as the hub. Connect each rem0te, OPNMGR or St0r installation directly to it with
   independent keys and approvals. Enforce host.json allowed_peers on both pairing roles, discovery
   handling, dispatch and receipt. Restrict supported extensions and routes to the kit candidates.
   The complete signed catalog also contains compatibility profiles outside this topology.
   Never forward events between spokes. Leave existing independent integrations unchanged on upgrade.
5. [Import selected companies](CUSTOMER_DIRECTORY.md) in either direction, then approve operational
   grants separately. Group approved links by ClientSt0r organization. Display source, freshness and
   conflicts per installation. Return ticket changes only to the originating installation and customer.

Use validated HTTPS throughout, including proxy-to-app hops across trust boundaries. TLS provides transport
confidentiality. Signed events provide authenticity and integrity. TLS terminators and endpoints can read
payloads. Protect private keys with the host keystore, encrypt durable payloads, redact secrets and never log
callback URLs. Use short-lived DPoP-bound access tokens for protected API calls. Follow the protocol for
rotation, replay stores, source checks and immediate revocation. Never use a status event as command authority.

## Transaction boundaries

**Sending.** Commit the business update, increasing source revision and durable outbox entries together.
Produce one strict catalog event per approved destination and mapping. Use stable source IDs and one
revision sequence per object and schema across event names (including raised, updated and resolved).
Retries preserve the ID and immutable body, with fresh delivery signatures. Check live grants again before
sending. Use bounded retries with jitter, dead letters and an audited redrive. Suppress echoes. Generate
local ticket responses from local state, never relay a remote envelope. Reconcile after downtime from
authoritative snapshots. Never infer recovery or deletion from silence.

**Receiving.** Authenticate the source, verify the raw signed bytes, time window, sender, receiver,
connection and event ID and validate the envelope before calling prepare. Use durable replay protection.
Load and lock the current connection and grant in the same transaction as the business change. Construct
the following binding entirely from trusted host records. Example values are illustrative.

```json
{
  "owner_id":"operator-1", "connection_id":"connection-9", "active":true,
  "local_app":"clientst0r", "peer_app":"rem0te", "peer_installation":"peer-installation-id",
  "local_tenant":"org-7", "remote_tenant":"business-3",
  "negotiated":{"rem0te-clientst0r":1}, "scopes":["events:publish"],
  "inbound_events":["alert.raised"]
}
```

Migrate integration/sync.sql with transactional tables. Never pass a caller-supplied change to apply.
The callback receives the prepared change with sanitized data and runs only on a newer revision.
Perform the domain write on the same database connection. Enqueue side effects instead of calling other
services inside the transaction. Roll back on exceptions and acknowledge only after commit.

| SDK | Candidate list and preparation | Within host transaction |
|---|---|---|
| Python agit8or_connect.sync | routes(catalog, local, peer, negotiated), prepare(catalog, binding, envelope) | apply_change(cursor, change, write, dialect='mysql') with DB-API tuple rows. For raw SQLite use BEGIN IMMEDIATE, dialect='sqlite' and placeholder='?' |
| TypeScript | syncRoutes(catalog, local, peer, negotiated), prepareSync(catalog, binding, envelope) | await applySync(query, 'postgres', change, write). Supply async query(sql, args) returning rows or [] on writes. Use 'mysql' with mysql2 |
| PHP Agit8or\\Connect\\Sync | Sync::routes($catalog, $local, $peer, $negotiated), Sync::prepare($catalog, $binding, $envelope) | Sync::apply($pdo, $change, $write) with exception mode and an active transaction |

Keep a unique domain link for each source object and mapped customer. Resolve ticket responses using
the original incident and approved peer. The sync cursor includes owner, connection, peer, tenant pair,
profile, schema and object. Re-pairing creates a fresh scope, so reconcile existing links before enabling.
Preserve cursors through restarts and retain receipts at least through the delivery and replay window.
Duplicate, stale and unchanged are successful no-ops. On equal revision with different data, record
a conflict for review in the transaction and leave domain state unchanged. An event ID reused for
another subject or payload raises an error. Quarantine after rollback. Audit outcomes without payloads.

See [pair-specific rules](profiles/MSP_INTEROP.md) and [readiness](PRODUCTION_READINESS.md).
The SDK cannot supply host database migrations, UI, background jobs or production approval automatically.
