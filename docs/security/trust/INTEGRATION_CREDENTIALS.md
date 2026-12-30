# Integration credentials

How Clientst0r keeps the credentials of connected systems, what it asks those systems for, which way data moves and what happens
when a connection is removed. Reviewed for version 3.17.930, commit `dd80a263d807504819afb73bc53eea4bc4e93ebe`, on
2026-12-29, mainly by reading the source. No vendor system was contacted for this review.

## Storage

* Credentials of connections are encrypted in the database with a key from `APP_MASTER_KEY`, which is kept outside the
  database (`vault/secret_fields.py`). Whoever holds the server and that key can decrypt them; the application has to.
* Forms never show a stored secret. When the address of a connection changes, the secret has to be entered again, so a stored
  secret isn't sent to a new address (`core/credential_destination.py`).
* A few optional keys are still read from `.env` in plain text: Mapbox, Bing Maps, Have I Been Pwned and the GitHub token for
  update checks. Database passwords are there too.
* Code that prepares AI requests is refused when it tries to open the credential of a connection ([AI data flows](AI_DATA_FLOWS.md#vault)).

## Separation between customers

A connection belongs either to one customer or to the company that runs Clientst0r. Data from a shared connection reaches a
customer only through a mapping. What isn't mapped stays unassigned, and only staff can see it. A shared connection still
holds one credential for many customers, so its rights at the vendor should be as small as the vendor allows.

## What is requested

"Granted at the vendor" means that Clientst0r uses whatever rights the administrator gave the application or account. It can't
make them smaller, so grant only what is listed.

| System | Access used or requested | Direction |
|---|---|---|
| Microsoft 365, reading | Application rights granted in the tenant (`.default`). Documented set, read-only: `User.Read.All`, `Group.Read.All`, `GroupMember.Read.All`, `Organization.Read.All`, `AuditLog.Read.All`, `Policy.Read.All`, `SecurityEvents.Read.All`, `ServiceHealth.Read.All` and others for the parts you use | In |
| Microsoft 365, ticket mail | `Mail.Read` or `Mail.ReadWrite` and `Mail.Send`; limit the application to the ticket mailbox in Exchange | Both |
| Microsoft 365, administration | A **separate** application, off at first: `User.ReadWrite.All`, `GroupMember.ReadWrite.All`, `User.RevokeSessions.All`, privileged device operations. Used after approval | Out, on request |
| Microsoft 365, documents | Rights of the signed-in user: `Files.Read` or `Files.ReadWrite`, optionally the `.All` form or `Sites.Selected`, and `offline_access` | Both |
| Sign-in with Entra ID | `User.Read`, `email` | In |
| Google Workspace licences | `auth/apps.licensing` through domain-wide delegation. Clientst0r only reads; the scope itself isn't limited to reading | In |
| QuickBooks Online | `com.intuit.quickbooks.accounting` (the vendor offers no smaller one for this use) | Both |
| Xero | `offline_access`, `accounting.transactions`, `accounting.contacts` | Both |
| Stripe, GoCardless | The API key or access token you enter | Out: customers, payments, refunds. In: status |
| Avalara, TaxJar | The key you enter | Out: document lines and addresses. In: tax |
| Pax8, Ingram Micro, TD SYNNEX | The API client you enter | Out: searches and orders. In: prices and status |
| HaloPSA | Scope `all`; limit it with the rights of the API user | In; notes and new tickets out |
| Other PSA systems | The API user you enter | In; notes or new tickets out where the vendor supports it |
| NinjaOne | `monitoring` | In |
| ConnectWise RMM | Read scopes for devices, companies and sites | In |
| Rem0te | `computers:read`; more through signed requests after pairing | In; requests out |
| Other RMM systems | The API key or user you enter. Clientst0r only reads | In |
| Intune | `.default`; `DeviceManagementManagedDevices.Read.All`. Actions use a separate credential | In; approved actions out |
| Jamf, Kandji, Apple Business Manager | A read-only role or token; Apple `business.api` | In |
| Android Enterprise | `auth/androidmanagement`, which allows management. The vendor has no read-only scope; Clientst0r only reads | In |
| Microsoft Defender | `.default`: `Alert.Read.All`; `Machine.Isolate` only if isolation requests are used | In; approved isolation out |
| Veeam, Proxmox Backup Server, Comet | A Backup Viewer, Audit or read-only administrator account | In |
| UniFi, Omada, Grandstream | The API key or local account you enter | In |
| Switches, routers and firewalls | SSH sign-in from the vault, to read the configuration | In |

There is no direct integration with firewall vendors other than the network controllers and the SSH configuration copies above.

## Removing a connection

* **Deleting** a connection deletes its stored credential here. Older backups still contain it in encrypted form.
* **At the vendor nothing changes.** Clientst0r does not call a revocation service for accounting, Microsoft 365 or the other
  API credentials. Remove the application, key or user at the vendor as well.
* A remote management connection that tickets refer to can be turned off but not deleted, so the history stays complete.
* Applications paired with Agit8or Connect are told that the connection was revoked, and their keys stop working at once.
* Copied customer data, tickets, documents and billing records stay after a connection is removed.

## Usage statistics and operational data

These are different things:

* **Usage statistics about you** (which features you use, how often, errors, identifiers) are not sent to the project or
  to an analytics service. Clientst0r has no component for that. "Reports & Analytics" in the menu works on your own database.
* **Operational data** is what you ask a connection to fetch or send: devices, tickets, invoices. It moves between your server
  and that system. Every connection is listed in [Outbound connections](OUTBOUND_CONNECTIONS.md).

## Evidence

Source: `vault/secret_fields.py`, `core/credential_destination.py`, `integrations/models/connections.py`,
`integrations/providers/`, `integrations/m365_tenant/fetch.py`, `integrations/m365docs/scopes.py`, `mdm/providers/`,
`backup_monitoring/provider_screens.py`, `integrations/removal.py`.
