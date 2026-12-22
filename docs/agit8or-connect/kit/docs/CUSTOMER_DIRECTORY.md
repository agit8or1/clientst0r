# Import customers in either direction

ClientSt0r is the hub. Each connected installation can supply selected customer names to the hub or
pull selected organizations from it. A new installation may start with zero customers and zero tenant
grants. ClientSt0r owns the consolidated organization and ticket records. Each source retains its own
identifiers and operational data.

## Operator workflow

1. Pair the two installations. Choose **Import from peer** or **Populate peer**. The exporting
   administrator selects companies to share on this connection. The accepting administrator reviews
   and applies the import locally. Populate peer offers records for the destination to pull.
2. Show the source, customer ID, proposed company name, possible local matches and proposed action.
   Start every selection at Skip. Allow Create, Link existing, or Rename where appropriate.
   Allow bulk approval of reviewed selections. Require manual decisions for ambiguous names and
   conflicting edits. Escape labels in the UI. Never match by name alone.
3. Bind each imported record to the owner's local organization, business, customer or account.
   A St0r backup client is a device and must not automatically become a company. If there is no
   customer entity, implement an account grouping and require explicit client membership.
4. Approve per-customer data access separately on both systems. An imported name grants no access
   to tickets, devices, credentials, billing or backups. Re-export to another installation only after
   explicit selection there, using the hub's local ID. Never automatically relay a source record.
5. Allow manual refresh or scheduled preview. Choose one name authority per link. Never bounce
   updates, auto-merge, propagate deletion or treat a missing result as permission to erase a customer.
   Pause on revocation. Keep an audit trail of administrator decisions and counts without raw names.

## Optional extension customer-directory/1

Both installations advertise extension customer-directory with version 1. Retain the negotiated
version from verified discovery. The importer requests the separate connection read scope
customers:discover. The exporter must explicitly approve it. It carries no tenant permissions.
Keep export selections empty by default, scoped to the owning operator and connection.
A legacy peer may offer id and label through signed proposed_tenants at pairing. Never fall back
to unfiltered tenant enumeration or reinterpret the existing mapped /customers response.

GET {api_base}/customer-directory uses the same verified HTTPS destination, DPoP-bound access token,
source policy, rate limiting, replay checks and live authorization as other protected resources.
Use no redirects and Cache-Control no-store. Require an active connection, negotiated version and
live scope. Reject unauthorized requests with 401 or 403. Return 200 JSON for a valid request.

```json
{"customers":[{"id":"account-7","label":"Example Company"}]}
```

Read the intersection of the current operator's authorized companies and the explicit selection on
this connection for every request. Return only stable, non-recycled source IDs and display names.
A selection has at most 500 distinct IDs. For larger directories use successive reviewed batches.
Reject invalid selections with 400. Never truncate silently. IDs are 1 to 128 and labels are 1 to 200
Unicode scalar values, excluding ASCII controls, DEL and strings of only spaces. No secrets or contacts.

## Host adapters

| SDK | Export | Preview | Commit one decision |
|---|---|---|---|
| Python agit8or_connect.directory | directory | preview | apply_customer |
| TypeScript | customerDirectory | previewCustomers | applyCustomer |
| PHP Agit8or\\Connect\\Directory | directory | preview | applyCustomer |

Export takes negotiated versions, effective scopes and prefiltered rows. Preview takes a trusted
binding (active, owner_id, connection_id, peer_installation, negotiated, scopes), the fresh response
and lookup(key). Return null for an unlinked row or exactly local_id, local_label and last_label as
strings. The latter is the last synchronized name. A divergent local edit requires review.
Store a unique key per owner, connection, peer installation and remote ID. Scope local IDs to the
same operator. Use a uniqueness constraint on the link key and reconcile existing mappings on re-pair.

Apply takes the preview arguments plus a locally authorized decision and a write(action,row,target)
callback. TypeScript callbacks are async. Supply the returned review digest and action create, link,
rename or skip. Link also needs a local_id verified against the current owner. Link preserves the
existing name. For rename the target comes from the persisted link. Unchanged rows need no write.
The digest detects stale state and is not authorization. Bind approved decisions including any link
target to the authenticated administrator and connection server-side. Re-fetch the selection before
commit, recheck grants, lock the connection and local records, and re-read links in the transaction.
Write the local company, unique link and audit entry atomically. On stale decisions, concurrent insert
or conflict roll back and refresh the preview. Never issue an operational grant inside this callback.

Example: OPNMGR offers account-7. ClientSt0r creates org-42 or links it to an existing organization.
The administrator can then offer org-42 to rem0te or St0r. Each destination chooses its own local ID.
No direct connection between the other products is required.
