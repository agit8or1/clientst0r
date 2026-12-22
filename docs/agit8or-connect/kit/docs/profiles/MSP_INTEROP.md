# ClientSt0r, rem0te, OPNMGR and St0r

Catalog 0.4.0 uses ClientSt0r as the hub in the application kits. Three connections carry all
six directions for a single installation of each product. Import companies in either direction via
[customer-directory/1](../CUSTOMER_DIRECTORY.md). These planned profiles require host implementations.
Health events are additive and require separate advertisement and explicit approval.

| Profile | First app sends | Second app sends |
|---|---|---|
| [opnmgr-clientst0r/1](OPNMGR_CLIENTST0R_1.md) | Alerts and optional firewall context | Ticket lifecycle |
| rem0te-clientst0r/1 | Endpoint alerts and device health | Ticket status |
| st0r-clientst0r/1 | Backup and restore alerts plus backup health | Ticket status |

The catalog retains opnmgr-rem0te/1, opnmgr-st0r/1 and st0r-rem0te/1 for compatibility.
The generated hub kits exclude them. The standalone backup feed below is also outside the hub flow.

## Host responsibilities

1. Pin the reviewed catalog. Advertise only implemented profiles and inbound event types. Negotiate the
   profile version on both ends and retain it on the connection. Each profile file in
   [integration-profiles](../../catalog/integration-profiles/) defines sender, receiver and data schema.
2. Require a valid signature, active connection, explicitly allowed event type and current
   `events:publish` grant for that customer. The sender uses its own customer ID in the envelope.
   Resolve it using the authenticated connection and remote tenant together. For rem0te, the mapped
   business must belong to the operator that owns that connection. Never infer identity from an asset name.
3. Match the negotiated profile and both app roles using the stored connection identity. Reject ambiguous
   routes. Require the specified data schema. Senders validate strictly. Receivers drop unknown fields,
   validate and only then record the event ID. Keep duplicate deliveries idempotent.
4. Scope each source object by connection, tenant, object type and source ID. Apply only newer revisions.
   Correlate ticket status by the originating incident ID. Restrict rem0te alerts to device or patch
   conditions and St0r alerts to backup or restore conditions. Never treat missing data as recovery.
5. All new messages are informational. No status change authorizes remote execution, backup, restore,
   firewall edits or an automatic ticket closure. Do not propagate a received notification back to its source.

The [reference test](../../conformance/test_55_four_apps.py) runs four peers and all twelve directions
with separate connection keys and customer mappings. It exercises signed delivery, duplicates, invalid data,
ungranted tenants, missing negotiation and revocation. The Python, TypeScript and PHP workers check the
same signed examples in CI. They do not start any of the four host products.

## Existing interfaces and rollout order

- ClientSt0r currently accepts the core alert events. OPNMGR includes a preview connector. Full
  inventory and ticket return need matching ClientSt0r handlers. Preserve the existing rem0te
  ticket-rmm-v1 integration until the replacement passes live checks with deduplication enabled.
- St0r and rem0te can use the separate [native backup adapter](../../typescript/src/st0r-feed.ts).
  This is a one-way v1 push to rem0te. The token selects one business and is unrelated to Connect keys.
  Supply an approved mapping, including the stable St0r server ID and numeric UrBackup client ID, from
  server-side configuration. Load the token from the host secret store. Do not accept these values from an event.

```ts
const transport = new GuardedTransport(destinations, approvedConnectionId, { totalTimeoutMs: 30000 });
const rows = await service.getBackups(String(mapping.clientId)); // service bound to mapping.serverId
const snapshot = { serverId: mapping.serverId, clientId: mapping.clientId, file: rows.file, image: rows.image };
const preview = await pushSt0rBackup({ mapping, snapshot, transport, origin, backupConnectionId, token });
```

The default dry run writes a preview audit record in rem0te. Review linking and warning results.
For an approved job pass `commit: true`. Each commit first checks the same body with a dry run.
Only completed file points and images marked restorable with positive size are eligible. The newest 50
points are sent together. The source does not prove restore success or integrity. A delta cannot delete
an old point. Scheduling, retries, token rotation and installation into St0r remain host work.

## Reproduce the offline checks

From the repository root, use Node 22.18+, Python SDK requirements and PHP with the SDK extensions.

```sh
(cd conformance && CONFORMANCE_REQUIRE_NODE=1 AGIT8OR_CONNECT_REQUIRE_PHP=1 python -m unittest -v test_55_four_apps)
python tools/check_host_contracts.py /path/to/trusted-checkouts
```

The second command also requires Python jsonschema. It executes selected source from the Git HEADs
of trusted sibling directories named clientst0r, OPNMGR, rem0te and St0r. It compares OPNMGR's
vendored PHP SDK, exchanges signatures with ClientSt0r's Python SDK and feeds St0r's actual SQLite
reader synthetic rows. It checks the transformed output against rem0te's published JSON Schema.
A live test still needs staging installations, real customer grant checks and confirmation of the
resulting application records.
