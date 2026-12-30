# Device management (MDM) integrations

Clientst0r reads managed-device inventory and compliance from the MDM provider each customer already uses and
puts it next to the asset, RMM and ticket data. It does not run an MDM server. The only device commands are
**lock** and **retire** for Microsoft Intune, each approved by a second person (106.4); there is no wipe. They have not
been tried against a live tenant.

Menu: **Assets → Device Management** (MSP technicians with *View integrations* at a customer;
connections need *Configure integrations*). Switch the module off in **Settings → Modules** to hide every page
and stop the sync job. Customer (portal) users never see managed-device data.

## Providers

| Provider | What to create (read-only) | Connection fields |
|---|---|---|
| Microsoft Intune + Entra ID | App registration in the customer's tenant; application permission `DeviceManagementManagedDevices.Read.All` (optionally `Device.Read.All`); admin consent by the customer's administrator (the connection page shows the consent link) | Tenant ID, client ID, client secret |
| Jamf Pro | API role with *Read Computers* and *Read Mobile Devices*, and an API client | Server URL, client ID, client secret |
| Kandji | API token with only the device list, details and status permissions | Subdomain, region, token |
| Apple Business Manager | API account with view permissions; download the private key | Client ID, key ID, private key (PEM) |
| Android Enterprise | Service account with the Android Management User role | Enterprise ID (one customer) or Cloud project ID (MSP-wide), service account key (JSON) |
| Mosyle | Not available: no official API documentation has been obtained | — |

Several connections per provider are allowed; each belongs to one customer. An MSP-wide Android Enterprise
connection lists the project's enterprises after its first sync; map each enterprise to a customer on the
Connections page (devices of an unmapped enterprise stay unmapped and are visible only to staff who reach every
customer).

Credentials are stored sealed and never shown again. To **rotate**, paste the new secret or key on the
connection: it is tested straight away and the rotation is audited. Record the secret's expiry date to get a
warning 30 days ahead. Every call verifies TLS, times out after 20 seconds and backs off once on rate limiting.

**Connection test** records the provider version, the permissions the provider reports for the credential and
what the connection can read. Permissions beyond read-only inventory (for example Intune
`PrivilegedOperations.All`) are flagged. Android's API has a single manage scope; Clientst0r enforces read-only
itself and only sends read requests.

## Inventory

Synced hourly by the scheduler (each connection at its own interval, default 4 hours) or with **Sync now**.
For each device: customer, name, platform (Windows, macOS, iPhone, iPad, Android), model, serial, OS version,
enrollment, last check-in, compliance, encryption, policy state, ownership, assigned user and, for corporate
devices where the provider returns them (Jamf, Android), installed apps. A value the provider does not report
is shown as *not reported*, never as "no".

Per-customer **policy** (Overview → Policy): record personal devices (off by default; app lists of personal
devices are never recorded), record apps, stale threshold, which alerts to raise and whether each new alert opens a
ticket.

Devices are matched to existing **assets** of the same customer by serial number (directly, or through the RMM
device with the same serial). Duplicates go to review; nothing is ever created or matched across customers.
An unmatched device stays unmatched. Technician decisions (match to a specific asset, leave unmatched) survive
later syncs. A device the provider stops reporting is kept and marked *no longer reported*.

## Compliance and alerts

Alerts: not compliant, not encrypted, no check-in within the stale threshold, no recent sync from a connection,
credentials expiring. They are deduplicated, resolve themselves when the condition clears, appear in the
Operations Center event list (source *Device management*) and, by customer policy, open one ticket each. While a
connection's data is stale only the stale-connection alert is raised.

## One device record

The **Device Workspace** of an asset shows its MDM records next to the RMM data, each with provider, last sync
and whether the data is current. **Device report** lists every device across asset, RMM and MDM sources (CSV
export) and the verified managed-device count per customer — a device enrolled with two providers counts once,
and only connections with a current sync count as verified. These counts are input for billing review, never an
automatic invoice change.

## Leavers and joiners

On a ticket, **Device steps** (in the closeout checklist header) adds device-management steps to the ticket's
checklist for a person (their email as the MDM reports the assigned user):

* Leaver: per assigned device a review and an authorized retirement (evidence required), then license
  recovery and a documentation update.
* Joiner: device assignment, enrollment, enrollment confirmed in the MDM inventory, documentation update.

Every step needs approval on the ticket before it can be completed. Clientst0r does not send the retire or
enrollment command; the technician acts in the provider's console and records the result.

Verification status: the provider clients are built from the vendors' official API documentation and tested
against recorded response shapes; they have not yet been run against a live sandbox tenant of each provider.
