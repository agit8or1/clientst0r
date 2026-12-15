# Threat intelligence ingestion API and adapter SDK (119.22)

Clientst0r's Threat & Exposure module accepts technology inventory, advisories, security news and
non-CVE threat records from tools it has no built-in adapter for. There are three ways in, and all of
them end in the same delivery code (`threat_exposure/connectors/sdk.py`):

| Way in | For | Where |
|---|---|---|
| File import builder | exports you upload by hand (CSV, XLSX, JSON, XML, scanner reports) | Threat & Exposure → Imports |
| REST pull / signed webhook connectors | tools with a read-only REST API or that can send webhooks | Threat & Exposure → Connectors |
| **Ingestion API** (this page) | tools and scripts that push records with an API key | `/api/threat-intel/v1/` |

The API is versioned in its path. Version 1 is stable: fields are only ever added; a field is never
renamed, removed or given a new meaning within `v1`. `GET /api/threat-intel/v1/` returns the version,
the limits and the field list of every endpoint, so a client can check what the server supports.

## 1. Set up a source and a key

1. Turn on Threat & Exposure, "Threat intelligence" and "Integration adapters" (Settings → Threat &
   Exposure). The API answers 404 while any of them is off.
2. Threat & Exposure → Connectors → **Add a connector**: kind **Ingestion API**, a key (for example
   `asset-tool`), the target (Technology inventory, Advisories, News or Threat records) and, for inventory,
   the customer (empty = MSP-wide: every record names its customer). The source is created disabled;
   enable it when the sender is ready. Disabling it stops the API at once (404); data already received is
   kept.
3. Settings → API keys → **Create**: limit the key to the resource **Threat intelligence ingestion** with
   **write** access (an unrestricted key is refused by this API), Permission Level Editor or higher, and
   the customer reach the sender needs. The key's owner needs "Manage integration adapters" for those
   customers; advisories, news and threats are shared by every customer and need it for every customer.

All of the key rules of the REST API apply: expiry, network rules, Read-Only keys never write, the owner's
current permissions, concurrency and per-key rate limits, and an audit entry for every call.

## 2. Endpoints

| Method and path | Body | Target |
|---|---|---|
| `GET /api/threat-intel/v1/` | — | version, limits, schema |
| `POST /api/threat-intel/v1/sources/<key>/observations/` | records | technology inventory (per customer) |
| `POST /api/threat-intel/v1/sources/<key>/advisories/` | records | advisory store (install-wide) |
| `POST /api/threat-intel/v1/sources/<key>/news/` | records | security news, metadata only (install-wide) |
| `POST /api/threat-intel/v1/sources/<key>/threats/` | records | non-CVE threat records (install-wide) |

The endpoint must match the source's target; a source of another target, a disabled source and an unknown
source all answer 404.

### Headers

* `Authorization: Bearer <API key>`.
* `Content-Type: application/json` — UTF-8 JSON, at most 1 MB.
* `Idempotency-Key: <1-100 visible characters>` — **required**. The same key with the same body returns
  the stored response again (with `Idempotent-Replayed: true`) and writes nothing; the same key with a
  different body answers 409. Keys are kept for 7 days per source. A hash of the body is a good key.

### Body

```json
{"records": [ ... ], "mode": "incremental", "organization": 12}
```

* `records` — 1 to 500 objects with only the fields listed below. A value is a string, number or boolean;
  lists only for list fields. Unknown keys or fields refuse the whole request (400, nothing written) so
  a typo is never silently dropped.
* `mode` — observations only: `incremental` (default; facts of records the request does not mention stay
  current) or `snapshot` (the request is everything the source knows for the customers in it: their facts
  from this source that are not in it are retired, kept as history, never deleted).
* `organization` — observations only: the customer id used for records without their own.

### Fields

**observations** (technology inventory, one fact per record)

| Field | Required | Meaning |
|---|---|---|
| `organization` | yes, unless the source or the body names the customer | customer id |
| `record_id` | one of record_id / serial / hostname | the device id in the sending tool |
| `hostname`, `serial` | | link to a documented asset of that customer (exact match, never across customers) |
| `kind` | default `software` | `os`, `software`, `firmware`, `hardware`, `patch_installed`, `patch_missing`, `protection`, `service` |
| `vendor`, `product`, `version`, `edition`, `build` | `product` | the fact; names are resolved through the product catalog (only an exact catalog match identifies a product) |
| `observed_at` | | ISO 8601 date-time |

**advisories**

| Field | Required | Meaning |
|---|---|---|
| `record_id` | record_id or cve_ids | the advisory id in the source; re-sending it updates the same advisory |
| `cve_ids` (list) | | CVE ids |
| `aliases` (list) | | other ids of the same advisory (deduplication across sources) |
| `title` | title or cve_ids | |
| `description`, `remediation` | | text |
| `vendor`, `product` | | the affected product |
| `affected_versions` | | constraints, e.g. `">=2.0, <2.4.1"`; several ranges separated by `;`; `"*"` = every version |
| `fixed_version` | | |
| `severity` | | `critical`, `high`, `medium`, `low` |
| `cvss_score`, `cvss_vector` | | 0-10 |
| `exploited` | | `true` / `false` |
| `status` | | `published` (default), `revised`, `rejected`, `withdrawn` |
| `published_at`, `modified_at` | | ISO 8601 |
| `references` (list) | | http(s) links |

**news** — `url` and `headline` required; `record_id` (default: the link), `summary` (shortened; the
article is never stored), `published_at`, `cve_ids` (list), `tags` (list).

**threats** — `threat_name` and `threat_kind` required (`campaign`, `phishing`, `bec`, `identity`,
`supply_chain`, `vendor_compromise`, `rmm_compromise`, `cloud_incident`, `vendor_breach`,
`auth_provider_incident`, `browser_extension`, `eol`, `update_withdrawn`, `update_defective`,
`config_recommendation`, `industry`, `regional`, `outage`); `record_id`, `description`, `industries`,
`regions`, `tags`, `references` (lists), `vendor`, `product`, `severity`, `published_at`. A threat record
never marks a customer as affected by itself: correlation (119.10) at most asks for verification.

### Responses

```json
{"api_version": "1", "ok": true, "run": 4711, "status": "succeeded", "target": "inventory",
 "received": 3, "created": 3, "updated": 0, "unchanged": 0, "failed": 0, "skipped": 0, "duplicate": 0,
 "errors": [], "error": ""}
```

* `200` — accepted. `status` is `succeeded`, or `partial` when some records were refused: `errors` lists
  them (`record` is the 1-based position, at most 50 shown; all are on the source's page). A record for a
  customer the key may not write to is `skipped`, never written elsewhere.
* `400` schema or header problem (nothing written), `401` / `403` key problems, `404` source not found or
  module off, `409` Idempotency-Key reused with another body, `413` too large, `429` rate limited
  (`Retry-After` in seconds), `500` the store failed (retry with the same Idempotency-Key).

Limits: 500 records and 1 MB per request; 600 requests per hour per key (plus the key's own limit) and the
install's per-receiver ingest limit per source (Settings → Events), shared with webhook receivers.

## 3. Examples

Files in `docs/threat_intel/examples/` are used by the test suite (`threat_exposure.tests.test_ti_ingest`),
so they stay valid.

```bash
curl -sS -X POST https://clientst0r.example.com/api/threat-intel/v1/sources/asset-tool/observations/ \
  -H "Authorization: Bearer $CLIENTST0R_KEY" -H "Content-Type: application/json" \
  -H "Idempotency-Key: $(sha256sum observations.json | cut -c1-64)" \
  --data-binary @docs/threat_intel/examples/observations.json
```

Python (standard library only): `docs/threat_intel/examples/ingest_client.py`

```bash
CLIENTST0R_URL=https://clientst0r.example.com CLIENTST0R_KEY=... \
  python3 docs/threat_intel/examples/ingest_client.py feed-x advisories docs/threat_intel/examples/advisories.json
```

## 4. Adapter SDK (Python, inside Clientst0r)

Code that runs inside Clientst0r (a new built-in connector) uses `threat_exposure.connectors.sdk`; the
file import builder, the REST pull and webhook connectors, the ingestion API and the scanner imports all
deliver through it.

```python
from threat_exposure.connectors import sdk


class MyToolAdapter(sdk.Adapter):
    key = 'mytool'
    name = 'My tool'
    targets = ('inventory',)
    mapped = False                     # records are already in the canonical fields above

    def records(self, connector, checkpoint):
        for device in read_my_tool():   # read-only, through threat_exposure.http (the safe client)
            yield {'record_id': device['id'], 'hostname': device['name'], 'kind': 'software',
                   'vendor': 'Mozilla', 'product': 'Firefox', 'version': device['firefox']}


delivery = MyToolAdapter().run(connector)      # Delivery: created / updated / failed / errors
```

* `mapped = True` adapters return raw records; they go through the connector's field mapping
  (`mapping.map_record`: fixed JSON paths and the fixed transform list — never code).
* `sdk.deliver(connector, target, values, run, full_sync=..., ...)` is the single entry point;
  `sdk.advisory_record`, `news_record`, `threat_record` and `scanner_finding` validate one canonical record
  (`sdk.RecordError` names the field).
* Rules: read-only towards the other system, outbound calls only through `threat_exposure.http` and never
  while a page renders, customer data names its customer explicitly, no customer inventory is ever sent out.

## 5. Scanner export files (119.23)

Imports → New import → "Vulnerability scanner findings": a Nessus v2 file (`.nessus`), a Greenbone /
OpenVAS XML report, or a CSV export (built-in mapping templates for Nessus / Tenable, Qualys and Rapid7
CSV layouts; any other CSV maps column by column). Findings are stored per customer (Imports → Scanner
findings), a later complete export of the same source marks missing findings as no longer reported, and
the operating system the scanner identified feeds the technology inventory. The formats were implemented
from public format documentation and are tested with synthetic files only; native scanner APIs need vendor
credentials and are not built.
