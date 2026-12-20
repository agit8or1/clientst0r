# Threat intelligence: integration setup (119.30)

Threat intelligence matches advisories against each customer's **technology inventory**. This page lists every
way data gets into that inventory (and into the intelligence itself), what to set up for each, and what is
known not to work yet. Switches and permissions are in the [administrator guide](ADMIN_GUIDE.md); the push API
is in the [ingestion API guide](INGESTION_API.md); the provider capability matrix is in
[PROVIDERS.md](PROVIDERS.md).

Every integration is optional. Clientst0r runs with none of them (documented assets and services are an
inventory source of their own).

## 1. Integrations you already have (no extra setup)

With *Customer impact assessment* on, the `ti_inventory` task reads what existing integrations have already
stored. Nothing new is fetched from them for this.

| Source | Inventory it gives | Set up in |
|---|---|---|
| Documented assets and external services | OS, hardware, firmware, service products | the customer's assets and services |
| Customer 360 business applications and cloud services | products and versions | Customer 360 |
| RMM connections (NinjaOne, Datto RMM, ConnectWise Automate, Atera, Tactical RMM, Syncro RMM and the other supported RMMs, Rem0te) | device OS, software and versions | Integrations → RMM |
| Device management (Intune, Jamf, Kandji, Android Enterprise) | device OS, hardware, apps | Integrations → device management |
| UniFi, Omada, Grandstream controllers; network configuration backups | network device firmware | Integrations |
| Endpoint protection and backup integrations | protection and backup products | Integrations → security vendors / backups |
| Microsoft 365 | Entra ID device operating systems (from the stored sync) | Integrations → Microsoft 365 |

Each inventory row keeps its source, its last synchronization and until when it counts as fresh. A
disconnected or failed connection is held: its rows age into *stale*, they are never shown as current.

### Microsoft 365 security refresh

Optional, off by default: *Scheduled Microsoft 365 security refresh* re-reads the security part of each active
Microsoft 365 connection once a day with its existing app registration. See the administrator guide, section 6,
for exactly what is read and how failures are kept. Native vendor consoles and firewall APIs are **not** read
directly: that needs vendor credentials and APIs that are not configured here.

## 2. File imports

**Threat & Exposure → Imports** (permission *Manage integration adapters*): CSV, XLSX, JSON or XML exports and
scanner reports. Upload, map the columns (or reuse a saved mapping template), preview, then commit. Row errors are
kept redacted and downloadable as CSV.

### Scanner findings

Scanner exports (see [INGESTION_API.md §5](INGESTION_API.md)) are stored as findings per customer and host. Open
findings that name a CVE are **correlation evidence**: an existing match on the same asset gains an evidence line
and, when it was *Version unknown*, *Patch status unknown*, *Requires verification* or *Not affected*, becomes
*Potentially affected* (a *Not affected* one is marked conflicting). A finding with no matching inventory creates
a match of basis *Vulnerability scanner finding*: *Potentially affected* while fresh (30 days), *Requires
verification* when older. A scanner finding alone never makes a customer *Confirmed affected*. Importing findings
queues the customer for reassessment.

## 3. Connectors

**Threat & Exposure → Connectors** (permission *Manage integration adapters*, switch *Integration adapters*).
Every connector is created disabled, its changes are audit-logged, and *Run now* needs *Run sync*.

| Kind | What it does | Notes |
|---|---|---|
| REST pull | reads a read-only JSON API on a schedule and maps records with JSON paths | https only, on an allowed host; credentials encrypted |
| RSS / Atom pull | reads a feed on a schedule into news, advisories or threat records | install-wide only (no customer); https only; conditional requests (ETag / Last-Modified); at most 500 items per run |
| Signed webhook | accepts signed pushes from a tool | the secret can be rotated on the connector page |
| Ingestion API | accepts pushes with an API key | [INGESTION_API.md](INGESTION_API.md) |
| Existing security alert receivers | turns alerts already received by the SIEM webhook endpoints and security vendor connections into inventory | nothing is fetched; choose the receivers by id; a customer connector may use only that customer's receivers; targets the inventory only; reads alerts after the last one it read |

Scheduled connectors run in the `ti_connectors` task when due (their interval, with back-off after failures).

## 4. Intelligence sources

Feeds are set up in **Intelligence sources** (administrator guide, section 4). STIX / TAXII collections resolve
relationships across pages and runs: an indicator or campaign that names a threat on another page, or in a later
run, still adds its industries and regions to that threat (bounded memory of recent object ids); restricted
markings are honoured on every page.

## 5. Rem0te and other Agit8or peers

Rem0te's device and software inventory and its alerts are read from the existing pairing (section 1). Rem0te
security findings, OPNMGR firewall data and m0nitor monitoring data need an agreed Agit8or Connect capability.
None is agreed: the proposal is in `INTEGRATION_COORDINATION.md` §17, and nothing is called until both sides
agree (119.26, blocked).

## 6. Known gaps (not verified)

- No connector, source or the Microsoft 365 refresh has been run against a live third-party service from the
  test suite; tests use recorded or synthetic answers.
- Syncro RMM field names were checked against Syncro's public OpenAPI reference (2026-12-20), not against a live
  account; agent data (OS, hardware, addresses) is read only when present.
- OpenPGP signatures of vendor advisories are not checked (needs a dependency that is not approved).
