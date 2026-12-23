# Connected Applications (Agit8or Connect)

Agit8or Connect pairs this installation with another application so the two can exchange signed events and
reach an explicit list of customers. It is **off by default** and still an early release: the design and code
have not been independently reviewed, so treat it as a preview and read the
[limitations](agit8or-connect/LIMITATIONS.md) before enabling it. Pairing is limited to the permissions
currently marked available (reading the connection and the granted customers, and sending events); others are
listed as planned.

Screenshots: [Connected Applications](images/github/connected-apps-dark.png) ·
[a connection](images/github/connected-app-detail-light.png) ·
[diagnostics](images/github/connected-app-diagnostics-dark.png).

<!-- guide-figure: guide-connected-apps -->
![Connected Applications with numbered callouts on the connections list, Connect, Create invitation code and the emergency kill switch](images/guides/guide-connected-apps.png "Administration → Integrations → Connected Applications.")

1. Connections: the applications paired with this installation, and their health.
2. Connect an application: start pairing from this side.
3. Or create an invitation code for the other application to use.
4. Emergency kill switch: stop every connection at once.
<!-- /guide-figure -->

## Turning it on

A superuser opens **Administration → Integrations → Agit8or Connect**, turns it on and sets the **public address**:
the https address other applications reach this installation at, in canonical form (for example
`https://psa.example.com`: lower case, no path, no trailing slash, no `:443`). Turning it on, or changing the address
while it is on, asks for your password (and authenticator code) again; the change takes effect at once, with no
restart, and is recorded in the audit log. Nothing is set in `.env`: an `AGIT8OR_CONNECT_ENABLED` /
`AGIT8OR_CONNECT_PUBLIC_URL` value an earlier release read from `.env` was copied into Settings once by the 3.17.921
upgrade and is no longer read.

The pages are then under **Administration → Integrations → Connected Applications**. Pairing and approval are refused
until the public address is set. The permission **Manage connected applications** is needed to change anything
there. Turning Connect off keeps every connection, customer link, event and audit record.

## Connecting

- **Pairing code.** Create a one-time code (valid 10 minutes, five wrong tries lock it) and enter it, with this
  installation's address, in the other application. Works with any application that implements
  `agit8or-connect/1`.
- **Quick Connect** (protocol 1.1, optional, separate switch under **Connected Applications → Network**, which
  needs your password to turn on). A five-step wizard checks the other application's address and certificate,
  you approve its addresses, permissions and customers, and you finish in the other application's own admin
  page. No passwords are exchanged. Applications without Quick Connect keep using pairing codes.

A connection goes live only after both sides approved the permissions and customers, each side approved the
other's addresses (a different address, a range or a private address needs a second administrator), and a full
connection test passed. Until then the other application can reach only its test, capability and health
endpoints.

## Network rules (default deny)

Every Connect endpoint refuses a request (403 `source_not_authorised`) until its source address is allowed
both installation-wide (Connected Applications → Network) and on the connection. Rules cover exact addresses
and ranges, IPv4 and IPv6, and a deny always wins. Allow-all and over-broad ranges are refused. Outbound,
each connection sends only to an approved host and port, with every resolved address checked on every send
(DNS rebinding is refused), certificates always verified, no redirects or proxies, and loopback, link-local and
metadata addresses always refused. Network changes show a preview, need your password, and need a second
administrator when they widen access. Recovery from the server:
`manage.py connect_source_rules list|add|remove|enforce`.

Quick Connect, when this installation is the answering side, accepts the other application's address on port
443. Under Network → Quick Connect → **Initiator ports** an administrator can ask for another port (for example
8443 behind a reverse proxy); it is accepted only after a second administrator approves it, and ports below 1024
and well-known database, cache and cluster ports are refused. Removing a port takes effect at once.

## Health, reconnection and alerts

Active connections show **Connected**, **Degraded**, **Offline** or **Security Blocked** next to their setup
status. A monitor task (**Agit8or Connect Monitor**) checks healthy connections every minute and retries
network failures with growing delays. Security problems (key or certificate mismatch, identity change, invalid
signature, changed destination) never retry: the connection is **Security Blocked** until an administrator
retests it. Events wait while a peer is offline and are delivered oldest first on recovery; after 7 days they
move to the failed list.

When the other application suspends the connection (or stops everything with its kill switch), this side shows
**Suspended by the other application**: nothing is blocked or revoked, it is checked every 15 minutes, events
wait, and it reconnects by itself once the other administrator resumes it; nobody pairs again. When the other
application revokes the connection, this side is Security Blocked with the reason **Revoked by the peer**
(the revoking side keeps answering that, on its token endpoint only, for 7 days).

Alerts (email, system warning, bell notification) fire for Degraded, Offline, Suspended by the other
application and Security Blocked, at most one
per connection and status every 30 minutes. Each connection has an Alerts card: **Mute** for 1 hour to 7 days
(Security Blocked always notifies) and an optional ticket per incident under a chosen customer record.
Incidents also appear in the Events list under the source *Connected applications*, and the webhook
`connected_app.status_changed` is sent.

## Application switcher

When at least one other application is ready to open, a **Switch application** button (a grid icon) appears in
the top bar, right of the logo. Without one there is no button and no empty space.

The menu lists:

- connections that are **Connected**, **Degraded** or **Offline**, for people with the connected-applications view permission (`view_app_connections`);
- RMM connections whose console address passes the console-link check, for people with **View integrations** (`integrations_view`)
  who can reach that connection's customer.

Suspended, Security Blocked, revoked and unfinished connections are not listed, and customer users never see
the menu.

Each entry shows:

- the application's name;
- its status from the last stored check, with the time of that check. A result that is too old reads
  **Status unknown**, never Connected.

Opening the menu never contacts the other application. An Offline entry still links, because the browser may
reach it when this server cannot.

Links open the other application's home page in a new tab, using the address approved at pairing (or the RMM
console address). Only the scheme, host and port are used: no path, query, customer, user or credential is
added. The other application asks for its own sign-in.

When a customer is selected, an application where that customer is not mapped is shown disabled, with the
reason. Opening a specific customer in the other application needs a link format the other application
advertises. None is agreed yet (proposals CX-1/CX-2 in `docs/ux/CROSS_APP_UX_CONTRACT.md`), so the
`APP_SWITCHER_CUSTOMER_LINKS` setting stays off and has no effect until then.

## Customer synchronization (customer-directory/1)

Clientst0r is the hub for company names. Each connected application (Rem0te, OPNMGR, St0r) can supply selected
customer names to Clientst0r, and Clientst0r can offer selected organizations for the other application to pull. Both
installations must advertise the extension `customer-directory` version 1 in their identity-checked discovery
documents. On a connection paired before the extension existed, open **Connected Applications**, choose the
connection, **Customers**, and run the capability check; it re-reads the other application's discovery document and
stores what was negotiated. If the other application does not offer it, nothing here is available for that connection.

What synchronization shares and what it does not:

- Only an id and a display name per company. No contacts, addresses, tickets, devices, credentials, billing or backups.
- The `customers:discover` scope lets the importer list the companies the exporting administrator explicitly offered.
  It grants no access to any customer data.
- A company that is imported or linked never receives tenant grants automatically. Operational access stays a separate
  approval on the connection's permission page, on both systems.

**Import from the connected application.** In the connection's Customers area choose the import page and fetch a
preview. Every row starts at **Skip**; nothing changes until an administrator picks a decision per row and confirms:

- **Create** a new local company (the proposed name can be edited; a name another company already uses is refused).
- **Link** an existing company (choose it from the suggestions or type its exact name; names are never matched
  automatically). Linking keeps the local name.
- **Rename**, **Keep local name** and **Take remote name** for a company that is already linked and whose name differs
  on the two sides. A change you did not decide stays as it is.

Suggestions (exact and normalized names, and close matches) are shown for review only and are limited for very large
company lists. A preview is valid for 30 minutes and can be applied once. Applying re-reads the other side's selection,
locks the connection and decides each row in its own transaction; a row that changed since the preview is reported as
changed and not applied, and the page asks for a fresh preview. At most 500 decisions are applied at a time; larger
directories are handled in successive batches. Audit entries record counts and decisions, not company names.

**Populate the connected application.** On the Offer page an administrator selects up to 500 local organizations to
offer on this connection. The selection is empty by default and per connection. The other application then pulls and
reviews it on its own side; it chooses its own local ids. A company that was imported from this connection is never
offered back to it, so records do not bounce.

**Ongoing synchronization.** On the settings page you can schedule previews (every hour, 6, 12 or 24 hours, weekly) or
leave them manual. A scheduled run only fetches a preview for review; it never applies anything. Each link has a name
authority, **hub** (Clientst0r) or **peer** (the other application), with a connection default for new links. Clientst0r
never deletes, deactivates or merges a company because the other side stopped offering it or removed it, and a
missing row is never treated as permission to erase a customer. Pausing or revoking the connection stops the exchange.

**Customers across connected applications.** Under Connected Applications there is a page with this title. It lists
each organization with its relationships to the connected applications and a per-organization detail page, with a search
box. It is built from the stored links.

Planned, not available yet: synchronizing more than ids and names (company details, sites, business contacts, assets,
endpoint and backup inventories, ticket details). That needs new negotiated contracts upstream; the proposal is in
`docs/agit8or-connect/proposals/MSP_CONTRACTS.md` and nothing in it is implemented or advertised.

## Status from Rem0te, OPNMGR and St0r (MSP status profiles)

Clientst0r advertises three profiles of the pinned catalog (0.4.0) and uses a profile only when the other application
advertises it too and the connection is for that kind of application:

| Profile | Received | Sent back |
|---|---|---|
| `rem0te-clientst0r/1` | endpoint alerts (`alert.raised` / `updated` / `resolved`), device health | ticket status for that alert |
| `opnmgr-clientst0r/1` | firewall alerts, firewall inventory and health, VPN status, security posture, configuration drift | ticket created, resolved, reopened, status changed |
| `st0r-clientst0r/1` | backup and restore alerts, backup health | ticket status for that alert |

How events are handled:

- Every event is signed and checked as before (connection, keys, time window, replay, customer grant with
  `events:publish`). Its data is then checked against the catalog schema. Fields the schema does not define are dropped
  and never stored, and data that does not match is refused.
- Each subject (incident, device, firewall, backup client) keeps the last revision applied. Older revisions and repeats
  change nothing. Two different reports with the same revision are recorded as a conflict and change nothing either.
  The receipt, the revision and the stored state are written in one database transaction.
- Reports are informational. Clientst0r never runs anything on an endpoint, firewall or backup server because of one,
  never restores a backup, and never forwards a report to a third application.

**Tickets.** They are off by default. Turn them on per connection under the connection's **Customers → Ongoing
synchronization** page (*Open a ticket for each reported incident*). With tickets on:

- Clientst0r opens one staff-only ticket per incident, except for incidents reported as `info` or `low`.
- When the customer already has the Rem0te ticket integration, that integration keeps ownership. Clientst0r links to
  its ticket and never opens a second one.
- A "resolved" from the reporting application is added to the ticket as a note and never closes it.
- Changes to the ticket's status go back only to the connection and incident that reported it, through the delivery
  queue with its retries.

**Health in Customers across connected applications.** Device, firewall and backup health are counted per state with
the time they were last observed. Four cases stay separate:

- **current:** reported recently;
- **stale:** older than one hour for devices and firewalls, or 36 hours for backups;
- **source disconnected:** the connection is no longer active;
- **not reported:** nothing has been received.

Stale or disconnected data is never shown as healthy, a resolved ticket is never taken as evidence that a device is
healthy, and a backup state is a backup status, never a verified restore.

Not available yet: linking the devices and backup clients that are reported to Clientst0r assets, and pulling a full
reconciliation from the other application (the 0.4.0 profiles only push). Neither has been run against live Rem0te,
OPNMGR or St0r installations; the tests use in-process reference peers and the catalog's own examples.

## Diagnostics

**Run diagnostics** on a connection checks fifteen steps (DNS, approved destination, TCP, TLS, certificate,
discovery and protocol, identity, source address, key and token, permissions, customer mapping, an authorised
operation, a signed test event, reverse connectivity, last success), each with a result and a next step. It
never changes the connection and never sends customer data; 6 runs per 10 minutes per connection. The history
shows each run and compares it with the previous one. **Export** gives JSON or text with tokens, keys,
signatures and pairing codes removed. The emergency **kill switch** blocks approvals while it is engaged; releasing it activates nothing.
Releasing the kill switch and resuming a suspended connection ask for your password (and authenticator code)
again. After five wrong passwords or codes within the lockout duration (Settings → Security), every password
confirmation is refused until you sign out and sign in again. Quick Connect works over HTTPS on port 443 only
and pairs only with exact addresses; use a pairing code for another port. The independent review of
2026-12-08 and its resolutions are in `docs/agit8or-connect/SECURITY_REVIEW_2026-12-08.md`.

The Rem0te link keeps working as before, and existing connections are not retested when upgrading. Clientst0r supports Rem0te's
ticket-rmm-v1 contract revisions 1 to 3 (Rem0te 0.26 and later) and uses a newer revision as revision 3; the
connection's checklist shows the revision Rem0te reports and the one in use. Details:
`docs/contracts/ticket-rmm-v1/README.md`.
