# Migrating from Atera or SuperOps

Clientst0r can read one customer at a time from Atera or SuperOps through their APIs and
bring it over through the same plan-based importer as the other sources (roadmap 95.1):
a plan you review before anything is written (the dry run), value mapping, duplicate
detection, a per-record error report, apply with a typed confirmation and a verified
backup, a verification report and rollback.

> **Status (roadmap 95.10).** Both sources are **built from the vendors' published API
> documentation and tested with synthetic responses shaped after it**
> (`imports/tests_psa_api_sources.py`). They have **not yet been run against a real or
> sandbox Atera or SuperOps account**. Field names that differ in a real account show up
> as records without values, or as a record type listed as unavailable with the API's
> reason, never as another customer's data. Run the first migration into a test customer
> and use the verification report before relying on it.

## Starting a migration

**Data Import → Migration rehearsals → New rehearsal**, then choose the source:

| | Atera | SuperOps |
| --- | --- | --- |
| API URL | empty (uses `https://app.atera.com`) | empty (uses `https://api.superops.ai`); `https://euapi.superops.ai` for EU accounts |
| API key | an Atera API key (Admin → API), sent as `X-API-KEY` | an API token (Settings → API token), sent as `Authorization: Bearer` |
| Account subdomain | not used | required: `yourco` of `yourco.superops.ai`, sent as `CustomerSubDomain` |
| Source organization ID | the Atera CustomerID | the SuperOps client accountId |

The key is stored encrypted, never shown again and never written to the logs or the error
messages. "Fetch source data" runs in the background (scheduler) and builds the plan.

## What comes over

| Atera | SuperOps | Clientst0r |
| --- | --- | --- |
| Customer address | Client sites | Locations |
| Contacts | Client users | Contacts (user's site linked as location) |
| Agents (devices) | Assets | Assets: name, type, serial, vendor, model, host name, IP, MAC, OS; source ids in custom fields |
| Tickets | Tickets | Tickets with status, priority and category mapped on the mapping page; the source number kept as the reference; requester, site and assignee (matched by e-mail to exactly one technician) linked |
| Ticket comments | Ticket conversations and notes | Ticket comments; internal comments and private notes stay internal |
| Work hours records | not read yet (listed as not supported) | Time entries, excluded from billing (billed in the source) |

Only records of the chosen customer are kept: every list is filtered by customer on
Clientst0r's side too, so an API filter that is ignored can never bring another
customer's records in.

## Limits and network behaviour

Requests have a 30-second timeout. Rate limiting (HTTP 429) and temporary server errors
(502, 503, 504) are retried up to three times with exponential backoff; a `Retry-After`
header is honoured up to 30 seconds. A record type the API refuses (401/403), does not
offer (404) or answers with a GraphQL error is listed as unavailable with the reason and
the rest of the customer still comes over. Outbound requests go through the same guarded
HTTP session as other integrations.

Not imported: contracts and invoices, attachments, knowledge base articles, and SuperOps
worklogs. The code: `imports/migration/atera.py`, `imports/migration/superops.py`.
