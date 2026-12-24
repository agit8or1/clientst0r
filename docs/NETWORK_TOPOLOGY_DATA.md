# Network topology from supplied data

Clientst0r builds topology maps and switch port maps from data **you supply**. It does not scan networks, speak
SNMP, LLDP or CDP, or query devices for this feature. Supply data as an uploaded CSV or JSON export, through the API,
or (when an integration already syncs neighbour or port data) from that integration.

## Turning it on

Settings, Integrations, **Network topology data** (superusers). Off by default. While off, the topology and port-map
pages, the review queue, uploads and the API are hidden or refused (404), site-collector neighbour and port rows are
ignored, and nothing is staged. Turning it off keeps every stored record.

## Review before anything changes

Every supplied row becomes a pending proposal. Nothing reaches the topology until a technician with **Edit assets**
for that customer approves it (Topology data, Review queue: select rows, Preview, Approve). Bulk approval is a
preview first; rows can also be rejected with a reason.

Devices are matched to assets of the same customer by **strong keys**: asset id, serial number, MAC address. A row
matched only by IP or name, or where several assets share a key, is flagged as a weak match: it is never approved
unless you tick the confirmation box. A row whose reporting device is not found cannot be approved.

## Move history

When approved data puts a device (by MAC) on a different switch or port than an earlier approved snapshot, a move
is recorded (from, to, data as-of time, source) and shown on the asset page and the topology page. Ports carrying
8 or more MACs are treated as uplinks and never start or end a move. Older snapshots never rewrite newer ones.

## Staleness and source

Every link and port entry shows its source (file name, API key name, collector) and the as-of time of the data.
`as_of` is when the data was true; it cannot be in the future. Links not refreshed for 30 days are marked stale.

## Neighbour columns (CSV header or JSON keys)

`local_asset_id, local_serial, local_mac, local_ip, local_name, local_port, remote_asset_id, remote_serial,
remote_mac, remote_ip, remote_name, remote_port, remote_description, protocol`

Needs at least one local identifier and `local_port`, and one remote identifier (asset id, serial, MAC or name).
`protocol` is `lldp`, `cdp` or `manual` (default `manual`). Sample: `docs/examples/topology/topology_neighbours_sample.csv`.

## Switch port columns

`switch_asset_id, switch_serial, switch_mac, switch_ip, switch_name, port, vlan, mac, ip, device_asset_id, device_serial`

Needs one switch identifier, `port` and `mac`. `vlan` is 0 to 4094. Sample: `docs/examples/topology/topology_ports_sample.csv`.

## Upload

Topology data page for a location: choose the kind, a `.csv` or `.json` file (up to 2 MB, 5000 neighbour rows or
20000 port rows) and an optional as-of time. JSON is a list of rows, or `{"as_of": "...", "rows": [...]}`. Unknown
columns refuse the file; an invalid row is refused on its own and listed with its row number and reason.

## API

Create an API key limited to resources with **Network topology data** (read for the schema, write to push). Keys
without resource limits are refused. The key's customer reach, level (Read-Only cannot push) and its owner's Edit
assets permission all apply.

```
GET  /api/topology/v1/
POST /api/topology/v1/organizations/<org id>/locations/<location id>/neighbours/
POST /api/topology/v1/organizations/<org id>/locations/<location id>/ports/
{"as_of": "2026-12-24T08:30:00Z", "rows": [ {"switch_serial": "SN-1", "port": "Gi1/0/1", "mac": "00-11-22-33-44-55"} ]}
```

A request returns 202 with `feed_id`, `accepted` and per-row `errors`; the rows wait in the review queue.

## Integrations

No existing integration syncs neighbour or switch-port data today, so nothing is mapped from integrations yet; when
one does, its mapper calls the same staging function (`network_discovery.topology_feeds.stage`, source kind
`integration`) and rows go through the same review. Tracked as roadmap 108.6.
