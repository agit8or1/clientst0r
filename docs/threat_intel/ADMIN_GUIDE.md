# Threat intelligence: administrator guide (119.30)

This guide is for the person who turns threat intelligence on, decides what it may download and who may see
it. Using the pages is described in the [Threat Intelligence chapter of the Threat & Exposure
guide](../THREAT_EXPOSURE.md#threat-intelligence). Connecting tools is in the [integration setup
guide](INTEGRATION_SETUP.md); pushing records from scripts is in the [ingestion API guide](INGESTION_API.md).

## 1. What it does and does not do

- Public vulnerability and threat information is downloaded once into Clientst0r and matched **locally**
  against each customer's own inventory. No customer inventory is sent to an intelligence source.
- It works without any RMM. Documented assets, services, imports and every supported integration count;
  Rem0te is one optional source among the others.
- Nothing is downloaded until an administrator enables both the feed switch and each source
  (`IntelSource.enabled`). Enabling a source is consent to that outbound traffic.
- Unknown is never "not affected", a stale or failed source never means a customer is safe, and only a
  deterministic product match with a version inside the affected range can be *Confirmed affected*.

## 2. Switches

All switches are in **Administration → Modules → Threat & Exposure**, group *Threat intelligence*. Every one
is off on a new install, and switching one off keeps the data it produced. Each is effective only while the
module and *Threat intelligence* are on (`threat_exposure.access.intel_feature_enabled`).

| Switch | What it allows | Also needs |
|---|---|---|
| Threat intelligence | the area itself | the Threat & Exposure module |
| Vulnerability feeds, Security newsfeeds | the scheduled downloads | each source enabled on its own |
| Customer impact assessment | the technology inventory and correlation | — |
| Automatic reassessment | re-correlating a customer when its inventory or the intelligence changes | — |
| Risk score contribution | matches counting in the 0–100 risk score | — |
| Automatic ticket generation | tickets from matches | *Automated ticket creation* |
| Remediation campaigns, Watchlists and briefings, Emergency notifications | each part on its own | — |
| AI processing (**OPTIONAL AI**) | AI drafts that use customer data | *AI assistance*, `psa_ai_enabled` |
| AI on public advisory text (**OPTIONAL AI**) | AI drafts from public advisory text only | *AI assistance*, `psa_ai_enabled` |
| Customer-facing intelligence reports, Customer portal visibility | customer-facing output | *Customer reports*, *Customer-facing risk visibility* |
| Scheduled Microsoft 365 security refresh | a daily read of each Microsoft 365 connection's security data (section 6) | *Customer impact assessment* (the inventory task runs it) |
| Integration adapters (Phase 118 group) | connectors, imports and the ingestion API | — |

## 3. Scheduled tasks

The tasks are created **disabled**; enable the ones you use in the scheduled tasks settings. A task whose
switch is off reports `skipped: ...` with the reason and changes nothing.

| Task | Command | Switch |
|---|---|---|
| `ti_feeds_vuln` | `threat_intel_feeds --kind vuln` | Vulnerability feeds |
| `ti_feeds_news` | `threat_intel_feeds --kind news` | Security newsfeeds |
| `ti_inventory` | `threat_intel_inventory` (Microsoft 365 security refresh when on, inventory, documentation gaps) | Customer impact assessment |
| `ti_correlate`, `ti_reconcile` | `threat_intel_correlate` (`--reconcile` daily) | Customer impact assessment |
| `ti_connectors` | `threat_intel_connectors` (REST, RSS / Atom and stored-alert connectors that are due) | Integration adapters |
| `ti_alerts` | `threat_intel_alerts` | Notification rules |
| `ti_briefings` | `threat_intel_briefings` | Watchlists and briefings |
| `ti_retention` | `threat_intel_retention` | Threat intelligence |

## 4. Sources

**Threat & Exposure → Intelligence sources** (permission *Manage intelligence sources*) lists the built-in
sources and any custom feed with licence, terms, poll interval, rate limit and health. API keys are stored
encrypted and never shown again. *Run now* queues a fetch; nothing is fetched while a page loads. Downloads go
through the guarded HTTP client (https only, host allow-list, size and time caps, rate limit); a host that is
not built in must be added to the allowed hosts first. The full list and each source's terms are in
[SOURCES.md](SOURCES.md).

### CVE List baseline from a file

To fill the CVE catalogue without downloading the whole CVE List repository from the network, download its
release archive yourself and import it:

    python manage.py threat_intel_cvelist_baseline /path/to/cvelistV5-main.zip [--dry-run] [--max-records N]

The command needs an enabled source whose fetcher is `cvelist` (`--source` to choose another key). It reads the
archive in place without extracting it (a nested `cves.zip` is unpacked to a private temporary file), accepts
only `cves/<year>/<n>xxx/CVE-….json` members whose file name matches the record id, refuses encrypted members
and archives over the member, size and compression-ratio caps, writes one fetch run and an audit record, and
leaves the incremental checkpoint alone. `--dry-run` reads and counts without storing.

OpenPGP signatures of vendor advisories are **not** checked: that needs a new dependency that has not been
approved (119.7).

## 5. Permissions

| Permission | Lets a person |
|---|---|
| `threat_view_intel` | see public threat intelligence |
| `threat_manage_intel_sources` | enable, configure and run sources (install-wide) |
| `threat_manage_catalog` | review the product catalogue and its queue |
| `threat_manage_watchlists` | manage watchlists and briefings |
| `threat_confirm_applicability`, `threat_mark_not_affected` | record a person's decision on a match |
| `threat_manage_campaigns` | run remediation campaigns |
| `threat_run_sync` | run connectors and imports now |
| `threat_manage_integrations` | create and change connectors, imports and ingestion sources |
| `threat_view_details` | see a customer's matches and inventory (customer impact) |

Customer-scoped permissions are checked per customer; a technician sees only the customers they are assigned
to. Every change to a source, connector, switch or decision is audit-logged.

## 6. Microsoft 365 security refresh (opt-in)

The full Microsoft 365 sync (Integrations → Microsoft 365 → *Sync now*) runs only when a person asks. With
*Scheduled Microsoft 365 security refresh* on, the `ti_inventory` task re-reads, at most once a day per active
connection and at most 25 connections per run, only the Secure Score, Conditional Access policies, Entra ID
devices, Defender alerts and directory roles, with the connection's existing app registration (no new
credential and no permission beyond what the full sync uses). Read-only Graph GETs only; a paging link to any
host other than graph.microsoft.com is refused before the token is sent. An endpoint that fails (for example a
403 because a permission was not granted) keeps the data the last sync stored and is recorded as failed — never
read as "no policies" or "no alerts". Users, licences, sites and the documentation are not touched, and the
connection's last sync time stays the time of the last full sync. Entra ID devices become operating-system
inventory for the customer.

## 7. OPTIONAL AI

The AI assists draft text only; nothing they produce is applied without a person. They need `psa_ai_enabled`,
*AI assistance* and the matching switch, use the install's AI policy layer, and every call is audit-logged with
whether customer data was sent. Assists on public advisory text (summaries, related advisories, product mapping
and category suggestions) send no customer data. Customer-wide drafts (executive summary, weekly briefing; *AI
drafts* on a customer's intelligence page) send that customer's match summaries and need *AI processing*.

## 8. Health, retention and backups

**Intelligence Health** shows each source's last success, failures and freshness, and each customer's inventory
sources with their last synchronization. Retention (`ti_retention`, by the `intel_*_retention_days` settings)
prunes finished fetch runs (the newest 20 per source are kept), superseded advisory revisions, old news items and
finished import runs; advisories, threats, customer matches, inventory, campaigns, tickets and audit records are
never pruned. The data lives in the Clientst0r database and is covered by the
normal backups.

## 9. Not verified here

The built-in sources and the Microsoft Graph refresh are exercised in tests with recorded or synthetic answers
only. They have not been run against the live services from this repository's test suite; check Intelligence
Health after enabling a source on your install.
