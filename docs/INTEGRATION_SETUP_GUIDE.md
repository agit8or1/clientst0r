# Clientst0r Integration Setup Guide

Complete guide for connecting PSA and RMM platforms to Clientst0r with exact connection parameters and setup instructions.

---

## One setup screen per provider

Every integration has its own configuration screen. The page of each category (PSA, RMM, accounting,
distributors, warranty, payments, device management, backup monitoring, security vendors, Office editors) shows one
tile per provider with its connections under it; **Add** on a tile opens that provider's screen at
`<category>/<provider>/new/` (for example `/integrations/accounting/quickbooks-online/new/` or
`/integrations/rmm/datto-rmm/new/`). The screen shows only the fields that provider uses, how it signs in, where in
the provider's portal the keys are, its setup steps, its redirect or webhook URL when it has one, and a link to the
provider's own documentation. Editing a connection opens the same screen for its provider; the provider of an
existing connection cannot be changed (add a new connection instead).

- Secrets are write-only: an edit screen shows "(unchanged)" or "Stored encrypted — leave blank to keep" and never the
  value. Leave the field blank to keep it.
- A field another provider uses is not on the screen and keeps whatever was stored.
- The old "create" addresses (`/integrations/create/`, `/integrations/rmm/create/`, `/integrations/accounting/create/`,
  ...) open the category's provider tiles.
- Providers listed under "Not supported yet" have no implementation and cannot be added.

## Who owns a connection

Integrations belong to the platform owner (the MSP). Add them from **global
view** (no customer selected) under **Administration → Integrations**
(`/integrations/`): a new connection is **platform-owned** by default. The
page lists every connection (PSA, RMM, UniFi, M365, Omada, Grandstream,
distributor and accounting) as tiles or a list, with its owner, status and last
sync; the buttons at the top add one.

<!-- guide-figure: guide-x3-integrations -->
![Administration, Integrations in global view: add buttons, the platform note, the search and view toggle, and a table of connections with owner, status and last sync](images/guides/guide-x3-integrations.png "Administration, Integrations, in global view.")

1. Add a connection: PSA, RMM, UniFi, M365, Omada, Grandstream, Distributor or Accounting.
2. Global view: new connections are platform-owned, and what they bring in reaches customers only through each connection's mapping.
3. Search by provider or connection name; Tile and List switch the layout.
4. Owner: Platform, or the one customer whose own connection it is.
5. Status of each connection (Off here: sync is switched off).
6. Configure opens the connection; Make platform-owned (customer-owned rows only) moves it to the platform.
<!-- /guide-figure -->
 Its data reaches customers only through the
connection's mapping:

| Type | How data is assigned to a customer |
|---|---|
| PSA | Each PSA company is mapped to a customer (**Administration → Integrations →** the connection **→ Map organizations**); its contacts and tickets follow the company |
| RMM | Each RMM customer (client) is mapped or imported as a customer; devices whose customer is not settled wait in **Review** |
| UniFi, Omada, Grandstream | Each controller site is mapped to a customer on the connection page; unmapped sites are skipped by imports |
| Accounting | Invoices belong to the customer billed; a platform connection handles every customer without its own connection |
| Distributor, payment, warranty, tax | Platform data with no per-customer split |

Data that maps to no customer stays unassigned and is shown only to platform
staff in global view. It is never filed under "some" customer.

A connection can instead be owned by **one customer**, for example that
customer's own Microsoft 365 tenant or on-site controller: pick the customer
under **Owner** when you add it, or add it from inside that customer.
Rem0te connections, and RMM connections paired for tickets, are always a
customer's own.

Who may manage what:

| Who | Platform-owned connections | A customer's own connections |
|---|---|---|
| Superuser, Django staff | Everything, from global view | Everything |
| MSP technician whose global role grants `integrations_configure` | Add, edit, delete, test, mappings, "Make platform-owned" | As today (per-customer role) |
| MSP technician whose global role grants `integrations_sync` | Sync and import | As today |
| MSP technician whose global role grants `integrations_view` | View, including unassigned data | As today |
| MSP technician without a global role | Nothing | As today |
| A customer's Owner or Admin | Nothing: not listed, not reachable, no credentials | Their own customer's connections, as before |
| Customer portal users | Nothing | Nothing beyond what they had before |

The **Administration → Integrations → Integrations** tab is shown to exactly these people: in global
view, superusers, Django staff and technicians whose global role grants `integrations_configure`,
`integrations_sync` or `integrations_view` (the `/integrations/` pages also need `integrations_view`);
inside a customer, MSP staff whose role there grants `integrations_view` (a technician with no global
role holds it there by the legacy rule). Customer users are not offered the tab. What each can do on the
page follows the table above.

Inside a customer, the Integrations page lists only that customer's own
connections, plus a read-only note naming the platform integrations that
supply its mapped data (customer users see only the kind of integration).

**Moving an existing connection to the platform.** Connections created before
platform ownership keep their customer. In global view, platform
administrators see a **Make platform-owned** button on each customer-owned
connection (or run `python manage.py integrations_ownership --make-platform
<type> <id>`; `--list` shows every connection's owner). Everything the
connection already assigned keeps its customer, and the mapping it used
implicitly is written out (RMM customers, a controller's sites). From then on,
new data that maps to no customer waits for platform staff instead of going to
the former owner. The change is audit-logged under both the former owner and
the platform.

---

## PSA Integrations

### ConnectWise Manage

**Base URL Format:**
```
https://na.myconnectwise.net
https://eu.myconnectwise.net
https://au.myconnectwise.net
https://your-custom-url.connectwise.com
```

**Required Credentials:**
1. **Company ID**: Your ConnectWise company identifier (e.g., `yourcompany`)
2. **Public Key**: API member public key
3. **Private Key**: API member private key
4. **Client ID**: Integration application ID (from Developer Network)

**Setup Instructions:**
1. Log in to ConnectWise Manage
2. Go to **System → Members** → Select API member
3. Navigate to **API Keys** tab
4. Click **New** to generate new API keys
5. Copy the **Public Key** and **Private Key** (save immediately - shown only once)
6. Get your **Company ID** from System → Company settings
7. Register at ConnectWise Developer Network to get **Client ID**
8. In Clientst0r, use full URL including region (na/eu/au)

**API Documentation:** https://developer.connectwise.com/

---

### Autotask PSA

**Base URL Format:**
```
https://webservices1.autotask.net/atservicesrest
https://webservices2.autotask.net/atservicesrest
https://webservices3.autotask.net/atservicesrest
...up to webservices20
```

**Required Credentials:**
1. **Username**: API user email address
2. **API Secret**: Generated API tracking identifier
3. **Integration Code**: Your integration vendor code

**Setup Instructions:**
1. Log in to Autotask PSA
2. Go to **Admin → Resources (Users)** → Select API user
3. Navigate to **Security** tab
4. Generate **API Tracking Identifier** (Secret)
5. Get your **webservices zone number** from API documentation
6. Request **Integration Code** from Autotask (required for production)
7. Base URL must match your assigned zone (webservices1-20)

**API Documentation:** https://www.autotask.net/help/DeveloperHelp/

---

### HaloPSA

**Base URL Format:**
```
https://yourtenant.halopsa.com
https://yourtenant.haloitsm.com
```

**Required Credentials:**
1. **Client ID**: OAuth2 application client ID
2. **Client Secret**: OAuth2 application secret
3. **Tenant**: (Optional) Multi-tenant identifier

**Setup Instructions:**
1. Log in to HaloPSA
2. Go to **Configuration → Integrations → HaloPSA API**
3. Click **View Applications**
4. Create **New Application**
5. Set **Authentication Method** to **Client ID and Secret (Services/Daemons)**
6. Select appropriate **Permissions** (read tickets, contacts, companies)
7. Copy **Client ID** and **Client Secret**
8. Base URL is your HaloPSA tenant URL

**API Documentation:** https://haloservicedesk.com/apidoc/

---

### Kaseya BMS

**Base URL Format:**
```
https://your-instance.kaseya.net
https://bms.kaseya.com
```

**Required Credentials:**
1. **API Key**: Generated API authentication key
2. **API Secret**: API secret token

**Setup Instructions:**
1. Log in to Kaseya BMS
2. Go to **System → Security → API Users**
3. Create **New API User**
4. Generate **API Key** and **Secret**
5. Assign appropriate **Role** (minimum: read companies, tickets, contacts)
6. Copy credentials immediately
7. Use your Kaseya instance URL as base URL

**API Documentation:** https://helpdesk.kaseya.com/hc/en-gb/categories/202373247

---

### Syncro

**Base URL Format:**
```
https://yourdomain.syncromsp.com
```

**Required Credentials:**
1. **API Key**: Generated API token
2. **Subdomain**: Your Syncro subdomain (e.g., `yourcompany` from `yourcompany.syncromsp.com`)

**Setup Instructions:**
1. Log in to Syncro
2. Go to **Admin → API Tokens**
3. Click **New API Token**
4. Enter **Name** (e.g., "Clientst0r Integration")
5. Copy the **API Key** (shown only once)
6. Extract subdomain from your Syncro URL
7. Base URL: `https://[subdomain].syncromsp.com`

**API Documentation:** https://api-docs.syncromsp.com/

---

### Freshservice

**Base URL Format:**
```
https://yourdomain.freshservice.com
```

**Required Credentials:**
1. **API Key**: Generated API key from profile
2. **Domain**: Your Freshservice domain (e.g., `yourcompany` from `yourcompany.freshservice.com`)

**Setup Instructions:**
1. Log in to Freshservice
2. Click your **Profile Picture** → **Profile Settings**
3. Scroll to **Your API Key** section
4. Copy or regenerate **API Key**
5. Extract domain from your Freshservice URL
6. Base URL: `https://[domain].freshservice.com`

**API Documentation:** https://api.freshservice.com/

---

### Zendesk

**Base URL Format:**
```
https://yoursubdomain.zendesk.com
```

**Required Credentials:**
1. **Email**: Admin email address
2. **API Token**: Generated API token
3. **Subdomain**: Your Zendesk subdomain (e.g., `yourcompany` from `yourcompany.zendesk.com`)

**Setup Instructions:**
1. Log in to Zendesk
2. Go to **Admin Center** → **Apps and integrations** → **APIs**
3. Navigate to **Zendesk API** tab
4. Enable **Token Access**
5. Click **Add API Token**
6. Enter **Description** (e.g., "Clientst0r")
7. Copy the **API Token** (shown only once)
8. Use admin email as username
9. Base URL: `https://[subdomain].zendesk.com`

**API Documentation:** https://developer.zendesk.com/api-reference/

---

### Alga PSA

**Base URL Format:**
```
https://algapsa.com
https://your-self-hosted-alga.example.com
```

**Required Credentials:**
1. **API Key**: from the Alga PSA settings
2. **Tenant ID**: your tenant's UUID

Clientst0r sends them as the `x-api-key` and `x-tenant-id` headers. Alga PSA support is newly added and has not been checked against a live instance.

---

### ITFlow

**Base URL Format:**
```
https://your-itflow-instance.com
https://yourdomain.com/itflow
```

**Required Credentials:**
1. **API Key**: Generated API key from ITFlow

**Setup Instructions:**
1. Log in to ITFlow
2. Go to **Settings → API Keys**
3. Click **Create API Key**
4. Enter **Name** (e.g., "Clientst0r Integration")
5. Copy the **API Key**
6. Use your ITFlow installation URL as base URL

**API Documentation:** https://docs.itflow.org/api_getting_started

---

### RangerMSP (CommitCRM)

**Base URL Format:**
```
https://api.commitcrm.com/api/v1 (Cloud)
https://your-server.com:8443/api/v1 (Self-Hosted)
```

**Required Credentials:**
1. **API Key**: Generated from RangerMSP admin panel
2. **Account ID**: (Optional) For cloud-hosted multi-account setups

**Setup Instructions:**
1. Log in to RangerMSP Admin Panel
2. Go to **Setup → Security → API Access**
3. Click **Generate New API Key**
4. Enter **Application Name** (e.g., "Clientst0r")
5. Select **Permissions** (Companies, Contacts, Tickets, Contracts)
6. Copy the **API Key**
7. **Cloud URL:** Use `https://api.commitcrm.com/api/v1`
8. **Self-Hosted:** Use `https://[your-server]:8443/api/v1`

**API Documentation:** https://api.commitcrm.com/docs

---

## RMM Integrations

### Customers, sites and device links

Each RMM connection is either **single customer** (every device belongs to the
customer that owns the connection) or **multiple customers** (each device is
filed under the customer the RMM reports for it). Set this under **Customers** on
the connection form. A platform-owned connection is always multiple customers.

On a multiple-customer connection a device is only shown on a customer's assets,
tickets, alerts and reports once its customer is settled: by an imported or mapped
RMM customer ID, or by a technician in **Administration → Integrations →** the connection **→ Review**.
A device the RMM moves to another customer is hidden until a technician confirms
the move. Devices are never filed under the connection owner as a fallback.
Review for a platform-owned connection is in global view.

| RMM | Customer | Site | Alerts tied to a device by | Open the device in the RMM | How verified |
|---|---|---|---|---|---|
| NinjaOne | Organization ID | Location ID (kept separate from the organization) | `deviceId` | Yes: a short-lived link from the documented dashboard-URL endpoint, fetched by the server when you click | Fixture tests against the v2 API spec. Not yet checked against a live account |
| Datto RMM | Site UID (Datto's site is the customer, so one site is one customer) | Same site | `alertSourceInfo.deviceUid` | Yes: the device's `portalUrl`, shown only on the platform's web host (for example `pinotage.centrastage.net`) | Fixture tests against the API v2 spec. Not yet checked against a live account |
| Atera | `CustomerID` | None (Atera has no site level) | `DeviceGuid`, matched to an agent of the same customer | Yes: the agent's `AppViewUrl`, only on `app.atera.com` | Fixture tests against a published copy of the v3 API spec. Not yet checked against a live account |
| ConnectWise Automate | Client ID | Location ID | `Computer.Id` | No documented URL. The page shows a copyable name and ID | Fixture tests against a published copy of the REST v1 spec. Not yet checked against a live server |
| Tactical RMM | Client ID from one `/clients/` read per sync. If that read fails, the client name (needs a one-time mapping) | Site ID (site names may repeat across customers) | `agent_id` | Yes, when **Web console URL** is set on the connection: `<console>/agents/<agent id>` | Fixture tests against the Tactical RMM source. Not yet checked against a live server |
| Syncro RMM | `customer_id` | None (Syncro has no site level) | `asset_id`, only when the asset and the customer agree | No documented asset URL | Fixture tests against the published OpenAPI reference. Not yet checked against a live account |
| N-able N-central | Customer ID | Site ID | `deviceId` of the active issue | No | Fixture tests against the N-able developer documentation. Not yet checked against a live server |
| N-able N-sight | Client ID | Site ID | The failing check's server or workstation ID | No | Fixture tests against the N-able developer documentation. Not yet checked against a live account |
| Kaseya VSA 10 | Organization ID | Site ID | Read per device (`/devices/{id}/notifications`), at most 1,000 devices per sync | Yes: the asset's `ExternalUrl`, only on the connection's own tenant host | Fixture tests against the VSA 10 REST API reference. Not yet checked against a live tenant |
| ConnectWise RMM | Company ID | Site ID | No alerts: the platform API has no alert list | No | Fixture tests against the platform's OpenAPI document as published with a partner tool (ConnectWise's own reference needs a partner login). Not yet checked against a live tenant |
| Pulseway | Organization ID | Site ID | Read per device (`/devices/{id}/notifications`) | Yes: the asset's `ExternalUrl`, on the **Web console URL** host or an Enterprise Server's own host | Fixture tests against the Pulseway REST API v3 reference. Not yet checked against a live account |
| MeshCentral | Device group ID (each device group is a customer) | None | No alerts: MeshCentral has events and notifications, not alerts | Yes: `<address>/?viewmode=10&gotonode=<node>` | Fixture tests against the MeshCentral source (meshctrl, meshuser). Not yet checked against a live server |
| Rem0te | Always the connection's own organization: a Rem0te API key sees one business only. The business is recorded on the first sync and a key for a different business stops the sync | Site ID, shown for reference | No alerts in the Rem0te API | **Connect with Rem0te**: `<Rem0te>/endpoints/<computer id>`, opened with the technician's own Rem0te sign-in. No key or remote access credential is stored or put in the link | Fixture tests against the Rem0te public API docs and source. Not yet checked against a live instance |

Device asset links follow the same rules for every RMM. They never cross customers:

- A unique serial matches. Placeholder serials ("To Be Filled By O.E.M.", "0", etc.) are ignored.
- A unique hostname matches only when the serial and site don't conflict.
- IP addresses are never used to identify a device.
- Duplicates and conflicts go to the review queue with the candidates and a plain explanation.
- A technician's link, "create new" or "leave unlinked" decision is kept across syncs.
- An RMM fills empty asset fields. It updates a field only while that field still holds the value the RMM last wrote, so technician edits are kept.

**After upgrading**, run one sync on each connection, then preview and apply reconciliation:

```bash
python manage.py rmm_reconcile                 # dry run: counts only, nothing saved
python manage.py rmm_reconcile --apply         # make the changes
python manage.py rmm_reconcile --connection 3  # one connection only
```

It is safe to run again. Links to another customer's assets stop showing as soon as the update is applied, before reconciliation runs.

### NinjaOne (NinjaRMM)

**Base URL Format:**
```
https://app.ninjarmm.com
https://eu.ninjarmm.com
https://oc.ninjarmm.com
```

**Required Credentials:**
1. **Client ID**: OAuth2 application client ID
2. **Client Secret**: OAuth2 application secret
3. **Refresh Token**: OAuth2 refresh token

**Setup Instructions:**
1. Log in to NinjaOne
2. Go to **Administration → Apps → API**
3. Click **Add** to create new application
4. Select **OAuth** authentication
5. Set the **Redirect URI** the NinjaOne application requires (Clientst0r has no sign-in callback for NinjaOne: it takes the token you paste in)
6. Copy **Client ID** and **Client Secret**
7. Complete the OAuth flow in NinjaOne to get a **Refresh Token**; Clientst0r's connection form asks for exactly these three values
8. Use region-specific URL (app/eu/oc based on your instance)

**API Documentation:** https://ninjarmm.zendesk.com/hc/en-us/sections/360001438632-API

---

### Datto RMM

**Base URL Format:**
```
https://pinotage-api.centrastage.net
```

**Required Credentials:**
1. **API Key**: Platform API key
2. **API Secret**: Platform API secret

**Setup Instructions:**
1. Log in to Datto RMM
2. Go to **Setup → Account Settings → API Credentials**
3. Click **New**
4. Enter **Name** (e.g., "Clientst0r")
5. Copy **API URL**, **API Key**, and **Secret Key**
6. Use the provided API URL as base URL

**API Documentation:** https://help.aem.autotask.net/en/Content/2SETUP/APIv2.htm

---

### ConnectWise Automate (LabTech)

**Base URL Format:**
```
https://your-automate.server.com
https://automate.yourcompany.com
```

**Required Credentials:**
1. **Server URL**: Your Automate server URL
2. **Username**: API user account
3. **Password**: API user password

**Setup Instructions:**
1. Log in to ConnectWise Automate
2. Go to **Tools → User Accounts**
3. Create new user or use existing
4. Set **Security Class** with API permissions
5. Enable **API Only** account (recommended)
6. Use credentials for authentication
7. Base URL is your Automate server address

**API Documentation:** https://docs.connectwise.com/ConnectWise_Automate/ConnectWise_Automate_Documentation

---

### Atera

**Base URL Format:**
```
https://app.atera.com
```

**Required Credentials:**
1. **API Key**: X-API-KEY header value

**Setup Instructions:**
1. Log in to Atera
2. Go to **Admin → API**
3. View your **API Key** (shown as **X-API-KEY**)
4. Copy the API key
5. Base URL is always `https://app.atera.com`

**API Documentation:** https://app.atera.com/api/

---

### Tactical RMM

**Base URL Format:**
```
https://rmm.yourdomain.com
https://your-tactical-instance.com
```

**Required Credentials:**
1. **API Key**: Generated API token

**Setup Instructions:**
1. Log in to Tactical RMM
2. Go to **Settings → API Keys**
3. Click **New**
4. Enter **Name** (e.g., "Clientst0r")
5. Select **Permissions** (read agents, alerts, software)
6. Copy the **API Key** (shown only once)
7. Use your Tactical RMM API URL as the base URL (for example `https://api.yourdomain.com`)
8. Optional: set **Web console URL** to the address you open Tactical RMM at (for example `https://rmm.yourdomain.com`) to get "Open in Tactical RMM" links

**API Documentation:** https://docs.tacticalrmm.com/api/

---

### More read-only RMM providers

The seven providers below were added for installs that use another RMM. Each one only reads: no script, task,
patch, policy, alert change or remote-control action is ever sent to the RMM. Each was built from the vendor's
published API documentation (or, for MeshCentral, its source code) and tested against fixtures made from it; **none
has yet been confirmed against a live account**. If yours behaves differently from what is described here, please
open an issue with the error message (never the credentials).

Every one has its own setup screen under **Administration → Integrations → RMM**, with the fields below, and the same
customer, site and device-link rules as the providers above. Requests have bounded timeouts, and a 429 or 5xx answer is
retried a limited number of times with backoff.

### Syncro RMM

Agent-managed assets, RMM alerts, installed software and customers from Syncro. This is a separate connection from
the Syncro PSA connection (see [Syncro](#syncro) under PSA Integrations).

**Base URL Format:**
```
https://yourcompany.syncromsp.com
```
(the `/api/v1` path is added for you)

**Required Credentials:**
1. **API Key**: a Syncro API token

**Least privilege:** give the token read permissions for assets, RMM alerts and customers only.

**Setup Instructions:**
1. In Syncro, open your user profile → **API tokens** and create a token with read permissions for assets, RMM alerts and customers
2. In Clientst0r, add an RMM connection with provider **Syncro RMM**
3. Enter your Syncro address and the token, then save
4. Run a sync from the connection page

**What is synced:** assets that have a Syncro agent (assets without one are documentation-only and stay with the PSA
side), their customer, serial, online state (from the agent-offline trigger) and last sync time; RMM alerts (open
alerts in full, resolved alerts back to the last sync); installed applications.

**Limits:**
- OS, manufacturer, model, IP and MAC sit in agent data the API reference does not describe. They are read only when present under the names Syncro's agent-data page uses, and stay blank otherwise
- Syncro alerts have no severity in the API, so they are stored as warnings
- No "Open in Syncro" link: the API documents no asset URL
- Syncro allows 180 requests a minute per IP address

**API Documentation:** https://api-docs.syncromsp.com/

---

### N-able N-central

Devices, active issues, customers and sites from an N-central server.

**Base URL Format:**
```
https://ncentral.example.com
```
(the `/api` paths are added for you)

**Required Credentials:**
1. **User-API token**: the JSON web token of an API user. Clientst0r exchanges it for short-lived access tokens and keeps those only in memory

**Least privilege:** create a dedicated N-central user with a read-only role that covers only the customers to sync.

**Setup Instructions:**
1. In N-central, create a user for the integration with a read-only role covering the customers to sync
2. Go to **Administration → User Management → Users →** the API user **→ API Access → Generate JSON Web Token** and copy it
3. In Clientst0r, add an RMM connection with provider **N-able N-central**, enter your server address and the token, then save
4. Run a sync from the connection page

**What is synced:** devices (customer and site, OS, device class, last check-in); serial, make, model, IP and MAC when
a single device is refreshed from its asset record; active issues of every customer and site as alerts.

**Limits:**
- The API has no online flag: a device counts as online only when it checked in within the last 30 minutes. No check-in time means offline, never online
- The API documents no meaning for an issue's state. N-central's service state IDs are used, and an unknown value becomes a warning
- No software inventory and no "Open in N-central" link
- The API user's password expires after 90 days by default, which stops the API until it is reset. Generating a new token in N-central replaces the stored one: paste the new token into the connection
- N-central limits concurrent requests per endpoint and answers 429 when exceeded. After an N-central restart the token exchange is repeated automatically

**API Documentation:** https://developer.n-able.com/n-central/docs/managing-authentication

---

### N-able N-sight

Servers, workstations, failing checks, clients and sites through N-sight's Data Extraction API.

**Base URL Format** (the API server of your region; the email with your API key names it):
```
https://www.am.remote.management        (Americas)
https://www.systemmonitor.us            (US)
https://www.systemmonitor.co.uk         (UK)
https://wwweurope1.systemmonitor.eu.com (Europe)
```

**Required Credentials:**
1. **API Key**: the N-sight API token

**Least privilege:** the key sees only the client group of the user it belongs to. Create it as a user whose client
group holds only the clients to sync.

**Setup Instructions:**
1. In the N-sight dashboard, go to **Settings → General Settings → API** and generate an API key
2. In Clientst0r, add an RMM connection with provider **N-able N-sight**
3. Enter your region's API server as the base URL and the key, then save
4. Run a sync from the connection page

**What is synced:** servers and workstations per client and site (OS, IP, MAC, serial, make, model, online state, last
24x7 upload); failing checks and offline, overdue or unreachable devices as alerts.

**Limits:**
- N-sight accepts the API key only in the request address. Clientst0r keeps it out of logs, error messages and the stored URL, and does not follow redirects (a redirect would carry the key to another address)
- N-able allows at most 60 API calls a minute. Clientst0r paces its calls to stay under that, so a large account takes a few minutes to sync
- No software inventory and no "Open in N-sight" link

**API Documentation:** https://developer.n-able.com/n-sight/docs/getting-started-with-the-n-sight-api

---

### Kaseya VSA 10

Devices, notifications, installed software and organizations from Kaseya VSA 10 (not VSA 9). This is separate from
the Kaseya BMS PSA connection.

**Base URL Format:**
```
https://yourcompany.vsax.net
```
(the `/api/v3` path is added for you)

**Required Credentials:**
1. **Token ID** and **Token Secret** of a third-party token (sent as Basic authentication over HTTPS)

**Least privilege:** limit the token to the organizations to sync and to read permissions for devices, assets and
notifications.

**Setup Instructions:**
1. In VSA 10, go to **Configuration → API Access → Third-Party Tokens** and create a token with access to the organizations to sync and read permissions for devices, assets and notifications
2. In Clientst0r, add an RMM connection with provider **Kaseya VSA 10**
3. Enter your VSA 10 address, the token ID and the token secret, then save
4. Run a sync from the connection page

**What is synced:** devices joined with their asset records (OS, hardware, serial, IP and MAC, last seen, online
state), organization as the customer and site as the site; each device's notifications as alerts; installed software
from the asset list; an "Open in Kaseya VSA" link to the device's page on your tenant.

**Limits:**
- VSA 10's partner-wide notification list does not name the device, so notifications are read per device, for at most 1,000 devices per sync, to stay inside VSA 10's budget of 3,600 requests an hour. Devices past that limit have no alerts synced in that run

**API Documentation:** https://help.vsa10.kaseya.com/help/Content/2-Administration/configuration/api.htm

---

### ConnectWise RMM

Endpoints, companies and sites from the cloud ConnectWise RMM (the ConnectWise Asio platform). This is a different
product from ConnectWise Automate, which has its own section above.

**Base URL Format** (the region follows from the first characters of your client ID):
```
https://openapi.service.itsupport247.net                 (North America, client IDs starting 0e30)
https://openapi.service.euplatform.connectwise.com       (Europe, 0e31)
https://openapi.service.auplatform.connectwise.com       (Australia, 0e32)
```

**Required Credentials:**
1. **Client ID** and **Client Secret** of an API client (OAuth client credentials)
2. **Scopes** (optional): leave blank for `platform.companies.read platform.sites.read platform.asset.read`

**Least privilege:** grant the API client only the three read scopes above. A scope the client was not granted makes
the whole token request fail, so if you grant fewer, list exactly those in **Scopes**.

**Setup Instructions:**
1. In ConnectWise RMM, go to **Integrations → API Access** and create an API client with the read scopes `platform.companies.read`, `platform.sites.read` and `platform.asset.read`. Copy the secret: it is shown once
2. In Clientst0r, add an RMM connection with provider **ConnectWise RMM**
3. Enter your region's API address, the client ID and the client secret, then save
4. Run a sync from the connection page

**What is synced:** endpoints with their details (name, OS, hardware, serial, IP and MAC, installed software), company
and site names; online state and last seen from the agent heartbeat.

**Limits:**
- No alerts: the platform API only lets integrations create, update and delete alerts, and has no route that lists them
- ConnectWise's own API reference is behind a partner login. The routes come from the platform's OpenAPI document as published with a partner tool, and the heartbeat route from public partner clients
- The heartbeat is read best effort: when it fails, online state is unknown and the device is shown offline, never guessed online
- No "Open in ConnectWise RMM" link

**API Documentation:** https://developer.connectwise.com/Products/ConnectWise_Platform (partner login)

---

### Pulseway

Devices, notifications, installed software, organizations and sites from Pulseway's cloud or a Pulseway Enterprise
Server.

**Base URL Format:**
```
https://api.pulseway.com/v3      (Pulseway cloud)
https://pulseway.example.com     (Enterprise Server; the /api/v3 path is added for you)
```

**Required Credentials:**
1. **Token ID** and **Token Secret** of a Pulseway API token (sent as Basic authentication over HTTPS)

**Least privilege:** create the token for read-only use.

**Setup Instructions:**
1. In the Pulseway web app, open the API access settings and create an API token for read-only use
2. In Clientst0r, add an RMM connection with provider **Pulseway**
3. Keep the base URL `https://api.pulseway.com/v3` (or enter your Enterprise Server), enter the token ID and secret, then save
4. Optional: set **Web console URL** to your Pulseway web console address to get "Open in Pulseway" links (an Enterprise Server's own address is allowed already)
5. Run a sync from the connection page

**What is synced:** devices merged with their asset records (online state, organization and site, manufacturer, model,
serial, OS, IP and MAC, last seen, agent version, disks and network adapters); device notifications as alerts;
installed software.

**Limits:**
- Pulseway notifications have no resolved state: a notification that exists is treated as active
- The account-wide notification list names no device. It is read first, and per-device reads are skipped when there are no notifications and stop once every one is attributed
- Pulseway allows about 3,600 requests an hour per token and endpoint, and 100 failed requests a minute per IP address

**API Documentation:** https://api.pulseway.com/

---

### MeshCentral

Device groups and devices from a self-hosted MeshCentral server. MeshCentral has no REST device list: Clientst0r uses
the same WebSocket protocol as MeshCentral's own command-line tool (meshctrl) and sends only the read actions
`meshes`, `nodes`, `lastconnects` and `lastconnect`.

**Base URL Format:**
```
https://mesh.example.com
https://mesh.example.com/domainname     (a non-default domain)
```
The address must use https and its certificate must be trusted by this server. Plain http is refused because the
password would travel in clear, and certificate verification cannot be turned off.

**Required Credentials:**
1. **Username or login token name** and **Password**. A MeshCentral login token (`~t:…`) is recommended: it signs in without a second factor and can be revoked on its own. An account's own username and password also work when that account has no second factor

**Least privilege:** use a dedicated MeshCentral account with view-only rights on the device groups to sync, and sign
in with a login token of that account. The server-wide login key and a domain key in the URL are not supported.

**Setup Instructions:**
1. In MeshCentral, sign in as an account that can see the device groups to sync (a dedicated account with view-only rights on those groups is best)
2. Create a login token for it (**My Account → Login Tokens**) and copy its username and password
3. In Clientst0r, add an RMM connection with provider **MeshCentral**, enter the MeshCentral address, the token username and password, then save
4. Optional: set **Web console URL** only if people open MeshCentral at a different address than the one above
5. Run a sync from the connection page. Each device group becomes a customer

**What is synced:** device groups (as customers) and devices with name, hostname, OS, device type, the address the
agent connects from, online state and last connection; an "Open in MeshCentral" link to each device.

**Limits:**
- No alerts: MeshCentral's events and notifications are not alerts with a severity and a resolved state
- No serial, MAC, disks, network adapters or software: they need per-device calls that are not made
- When the server limits how many devices one view may show, the device list is read in pages

**API Documentation:** https://docs.meshcentral.com/meshctrl/

---

### Rem0te

Rem0te is a self-hosted remote support portal on RustDesk. The connection syncs a
business's computers so they link to that customer's assets, and puts a
**Connect with Rem0te** button on the asset and ticket pages for technicians.

**Base URL Format:**
```
https://remote.yourdomain.com
```

**Required Credentials:**
1. **API Key**: a Rem0te API key (`rk_…`) with the `computers:read` scope

**Setup Instructions:**
1. In Rem0te, go to **Administration → API Keys**
2. Create a key for the customer's business with the `computers:read` scope
3. Copy the key (shown only once)
4. In Clientst0r, switch to that customer's organization and add an RMM integration with provider **Rem0te** (superusers can also use the checklist at **Administration → Integrations → RMM · Rem0te**)
5. Use your Rem0te address as the base URL

A Rem0te key belongs to exactly one business, so each connection is single
customer and organization import doesn't apply. Add one connection per customer.
If the key on a connection is later replaced with a key for a different business,
the sync stops with an error instead of filing that business's computers here.

The button opens the computer's page in Rem0te. The technician's own Rem0te
account decides whether they can see it and connect. Clientst0r never holds a
RustDesk password or a session credential. Customers don't see the button or any
Rem0te details.

**Ticket integration (optional):** pairing a Rem0te connection for tickets uses the ticket-rmm-v1 contract.
Clientst0r supports contract revisions 1 to 3 (Rem0te 0.26 and later); see `docs/contracts/ticket-rmm-v1/README.md`.

**API Documentation:** `docs/PUBLIC-API.md` in the Rem0te repository (https://github.com/agit8or1/rem0te)

---

## Device management (MDM) integrations

Menu: **Assets → Device Management**. Clientst0r reads managed-device inventory and compliance from
Microsoft Intune (with Entra ID devices), Jamf Pro, Kandji, Apple Business Manager and Android Enterprise. It is
read-only: no lock, retire or wipe command is ever sent.

1. **Connections → Add** on the provider's tile (each provider has its own screen): pick the customer, enter the account reference (Intune
   tenant ID, Kandji subdomain, Android enterprise or project ID, or the Jamf Pro URL) and read-only credentials.
   Saving tests the connection and records the provider version, the permissions the provider reports and
   anything beyond read-only access. Paste a new secret later to rotate it (audited); record its expiry date for
   a warning 30 days ahead.
2. **Sync now**, or let the hourly scheduler sync each connection at its interval. Devices are matched to the
   customer's existing assets by serial number; duplicates wait for review and unmatched devices stay unmatched.
3. **Overview** shows per customer the devices that are not compliant, not encrypted, stale or unmatched;
   **Policy** sets the stale threshold, which alerts to raise, whether alerts open tickets and whether personal
   devices are recorded. **Compliance** lists the alerts (also in the Operations Center event list).
4. **Device report** puts asset, RMM and MDM facts per device side by side, with verified device counts per
   customer. The asset's Device Workspace shows the same MDM facts with their source and age.
5. On an offboarding or onboarding ticket, **Device steps** (closeout checklist header) adds approval-gated
   device review, retirement, license and documentation steps.

Full details: [Device management](DEVICE_MANAGEMENT.md).

## Monitoring health (is the integration really collecting?)

Security connectors, RMM connections and polled backup connections record whether each collection actually
worked, separately from what it found. **Security → Monitoring reliability** lists every
monitoring source per customer with its state — Healthy / quiet, Healthy / alerts, Degraded, Permission denied,
Source unavailable, Ingestion failed, Stale or Unknown — the last successful collection and the record counts.

- *Zero alerts is not the same as healthy.* A source shows Healthy / quiet only when an empty result was verified
  (a bounded check that the API really could have returned data). A webhook-only source cannot prove a quiet
  period and shows Unknown until something arrives.
- *Failures are retried, never switched off.* Waits grow after each failure (and follow the provider's
  Retry-After); technicians get one e-mail when a critical source fails persistently or goes stale, and one when
  it recovers.
- *Building a connector?* Follow the [Monitoring Health Standard](standards/MONITORING_HEALTH_STANDARD.md):
  raise on HTTP, permission and malformed-response errors, and implement the empty-window probe for your
  provider.

### Coverage gaps and alerts delivered late

When a source fails to collect — even once — Clientst0r records a **coverage gap** for that customer and source:
when coverage was last verified, when the outage started, how many reads failed and when collection worked again.
The page shows **Current health** (does collection work now?) and **Coverage** (were the alerts seen as they
happened?) in separate columns, each with an icon, a text label and a tooltip:

| Coverage | Meaning |
|---|---|
| Verified Quiet | Collection verified and uninterrupted; no alerts. |
| Active Monitoring | Collection verified and uninterrupted; alerts arriving in real time. |
| Coverage Gap | Interrupted now, or collecting again but the missed window is not resolved yet. The source shows *Healthy / recovering*, never quiet. |
| Recovered – Delivered Late | The missed window was retrieved and proven complete; its alerts were not seen in real time (*Recovered – None Missed* when it held none). |
| Partial Recovery | Only part of the window could be retrieved, or completeness could not be proven: alerts may be missing. |
| Unrecoverable Gap | The source cannot return past events for that window: alerts may be missing permanently. |
| Not Verified | No coverage claim is possible (webhook and SIEM push sources). |

![Monitoring reliability page: per customer, each source's current health next to its coverage — an open Coverage Gap, Active Monitoring, Verified Quiet — and the gap history with Recovered – Delivered Late, Partial Recovery and Unrecoverable Gap entries](images/github/monitoring-reliability-light.png)

- *Backfill.* After a recovery the scheduler asks the source for the window it missed, page by page, where the
  source supports it. Progress is saved after every page, so a restart continues where it stopped. Nothing runs
  while a page loads. Today two sources are backfilled:
  - **Proxmox Backup Server** backup runs (up to 7 days back).
  - **Rem0te alert feeds** of paired Rem0te connections. Rem0te numbers each customer's alert events with no gaps, so
    Clientst0r proves the missed window is complete when it holds every number up to Rem0te's newest. If Rem0te no
    longer returns part of the range, the hole in the numbers makes it Partial Recovery. The feed is listed as
    *Rem0te alert feed* on the reliability page, apart from the connection's computer sync.

  The shipped security vendor adapters cannot return history yet, and other RMM syncs read the current alert list
  only, so their gaps end as Partial Recovery (what the first read after recovery returned) or Unrecoverable Gap.
- *A 200 response is not proof.* A gap counts as fully recovered only when the provider declares how far back it
  keeps events, how results are ordered and how it signals the last page, **and** the retrieval reached that last
  page with nothing rejected and nothing older than the lookback.
- *Delivered late.* Each alert keeps the vendor's own event time next to the time Clientst0r received it, and the
  delay. A Rem0te alert raised during a gap of its feed is marked the same way, and its ticket says when Rem0te
  raised it and how late it arrived. Alerts first received after a gap carry a **Delivered late** badge on the security alert list and detail,
  the incident, the event list and detail, and the reliability page (**Delayed alerts** filter); the alert lists
  have a *Delivered late only* filter.

  ![Security alert list filtered to alerts delivered late, each with its Delivered late badge and delay](images/github/security-alerts-late-light.png)
- *Normal workflows, no shortcuts.* Backfilled alerts are deduplicated like any other (no second alert, ticket or
  incident), follow your alert-to-ticket rules — the ticket subject starts with `[Security][Delivered late]` — and
  join incidents as usual. A matching playbook still waits for approval unless it is set to run automatically.
- *Gap history.* Every gap stays listed (30 days on the page, longer in the database) after the source recovers;
  a later outage gets its own entry.

  ![Coverage history: an open gap, a Partial Recovery with alerts delivered late, recovered backup windows and an Unrecoverable Gap, with outage times, late counts, maximum delay and backfill state](images/github/monitoring-coverage-history-light.png)
- *Notifications.* **Security → Events → Ingestion health → Monitoring coverage**: e-mail technicians
  once when a critical source has been interrupted longer than a threshold (default 60 minutes, 0 = off) and once
  when a gap cannot be fully recovered (default on); switch backfill off or cap how far back it asks (default 168
  hours). Changes are recorded in the audit log.
- *Wallboards.* Add the **Monitoring coverage** widget (also in the *Security & Alerts* wallboard template). Its
  menu switches between current health and coverage per source, historical gaps (outage duration, alerts delivered
  late, maximum delay) and recent delayed alerts. It shows only the customers the viewer may see.

  ![Security & Alerts wallboard in dark theme with the Monitoring coverage table](images/github/wallboard-security-dark.png)
- *JSON feed.* `/security/events/sources.json` (schema 1.1.0) adds a `coverage` object per source; see the
  [standard](standards/MONITORING_HEALTH_STANDARD.md#65-coverage-gaps-recovery-and-backfill-110).

## Dashboard integration status strip and management portal links

The dashboard shows a compact strip of the configured integration connections you may see, next to the daily
summary (MSP staff only; inside a customer, people with an integration permission for that customer; technicians
limited to some customers see only those customers' connections). Every indicator comes from the health the last
sync stored, the same data as **Integrations → Integration health**; the strip refreshes every 60 seconds and never
contacts a provider to do so.

| Dot | Meaning |
| --- | --- |
| Green | The last sync succeeded and is within the connection's sync interval. This is the last successful sync, not a live connection check. |
| Amber | The last sync was partial, or the last success is older than the interval allows (stale). |
| Red | The latest sync attempt failed. |
| Grey | Never synced (or, for on-demand lookups, not used yet). |
| Blue | A retry you or a colleague started is running now. |

Connections that are turned off are not shown, and with nothing configured the strip is not drawn. Problems come
first; up to six indicators are shown, then **+N**. Hover an indicator for the connection, its status, last success,
last attempt and a short error summary (credentials, tokens and URL parameters are removed). Click the dot for
details: recent sync counts, the latest error, **View integration**, **Retry sync** (with the integration sync
permission), **Settings** (with the integration configure permission) and the Integration health page. The sliders
button lists every connection: pin, hide or reorder them, and choose icons only, problems only, or hide the strip;
these choices are saved to your account.

Clicking a provider's name opens its **management portal** in a new tab. Each connection's settings page has a
**Management portal** card. The address used is, in order: the address set for that connection (**Change portal
link**; the RMM connection uses its *Web console address* field and backup monitoring its *Console address*); the
provider's standard console where it is the same for everyone (for example the Microsoft 365 admin center,
QuickBooks Online, Xero, Stripe, Intune, Microsoft Defender, Sophos Central, Pax8, UniFi Site Manager); the
connection's own instance address where that is the console (for example HaloPSA, ITFlow, Freshservice, Zendesk,
Jamf Pro, SentinelOne, Proxmox Backup Server, Comet, Omada and GWN controllers), reduced to its address without a
path. Otherwise the connection's page in Clientst0r opens. Portal addresses must use https; plain http is accepted
only for an appliance on your own network (a private address or a local name) with **Allow plain http** ticked. A
portal address may not contain a user name, password, token, key or signature, or any of the connection's stored
credentials. E-mail intake mailboxes and connected applications have no address of their own: Microsoft 365
mailboxes open the Exchange admin center and a connected application opens its own address.

### Connected services widget

The **Connected services** dashboard widget shows the same stored health as larger tiles, one per configured
connection you may see (same access rules as the strip): the connection's name and provider icon, a status dot with
its label, when it last synced successfully (hover for the exact time, the last attempt and a short error summary),
how many records failed in the last attempt, and a clock mark when the data is stale. Green means the last sync
succeeded and is current; red, the latest attempt failed; amber, partial or stale; grey, never synced; a grey ring
and **Off**, the connection is turned off. Integration types you have not configured are not shown. Problems come
first; tiles that do not fit the widget are counted in **+N more · View all** (the Integration health page). Clicking a
tile opens the connection's management portal in a new tab, or its page in Clientst0r; problem connections offer
**Retry sync** to people with the integration sync permission. The widget menu can limit it to problems only.

The recommended layout places it in the bottom row (client health, today's schedule, connected services) when at
least one connection is configured; otherwise the other two share the row. Saved layouts are not changed: add it with
**Customise → Add widget**, or use **Apply recommended layout**. While the widget is on your dashboard the header strip
is not shown (the same information appears once). With no integration configured, only people who can configure
integrations can add it, and it then shows a single line pointing to **Administration → Integrations**.

## Troubleshooting

### Common Issues

**401 Unauthorized:**
- Verify credentials are correct
- Check if API user has proper permissions
- Ensure API access is enabled in source system
- Check if API keys have expired

**403 Forbidden:**
- User/API key lacks required permissions
- IP whitelist restrictions (if configured)
- Resource access limitations

**404 Not Found:**
- Base URL is incorrect
- Wrong API version in URL
- Endpoint doesn't exist (check provider API docs)

**429 Rate Limited:**
- Too many requests in time window
- Lengthen the connection's sync interval
- Contact provider to increase rate limits

**SSL/TLS Errors:**
- Self-signed certificates not trusted
- Certificate expired
- Wrong hostname in certificate

### RMM providers: common errors

- **Sign-in refused (bad credentials):** N-central: generate a new User-API token, or reset the API user's expired
  password (90 days by default). N-sight: check that the key belongs to the region's server you entered. Kaseya VSA 10
  and Pulseway: re-enter both the token ID and the token secret. ConnectWise RMM: check the region URL matches the
  client ID prefix and that the client was granted every scope requested. MeshCentral: "needs a second factor" means
  the account has two-factor sign-in, so use a login token; "No MeshCmd" means the account's site rights forbid tool
  sign-ins; a domain that needs a login key in the URL is not supported.
- **Rate limits (429):** Syncro allows 180 requests a minute per IP address, N-sight 60 calls a minute (paced by
  Clientst0r), Kaseya VSA 10 and Pulseway about 3,600 requests an hour, and N-central limits concurrent requests per
  endpoint. A 429 is retried with backoff; if it keeps happening, lengthen the connection's sync interval. MeshCentral
  temporarily blocks sign-ins after too many failed attempts: fix the credentials and wait before syncing again.
- **MeshCentral certificate not trusted:** Clientst0r always verifies the certificate and refuses plain http. Use a
  certificate from a trusted CA on MeshCentral, or put MeshCentral behind a reverse proxy that has one.
- **N-sight redirect error:** the base URL is not your region's API server. Clientst0r does not follow redirects
  because the API key is in the request address.

### Testing Connections

1. Save connection with all required credentials
2. Click **Test Connection** button
3. Review error messages for specific issues
4. Check application logs: `/var/log/itdocs/django.log`
5. Verify base URL is accessible: `curl -I [base_url]`
6. Test API credentials with provider's API explorer

### Getting Help

- Check provider's API documentation
- Review error logs for specific error messages
- Contact provider support for API access issues
- Open GitHub issue: https://github.com/agit8or1/clientst0r/issues

---

## Security Best Practices

1. **API Keys:**
   - Use dedicated API-only accounts
   - Grant minimum required permissions
   - Rotate keys regularly (quarterly recommended)
   - Never commit keys to version control

2. **Network Security:**
   - Use HTTPS for all connections
   - Implement IP whitelisting when available
   - Use firewall rules to restrict API access

3. **Monitoring:**
   - Enable audit logging in source systems
   - Monitor API usage and patterns
   - Set up alerts for failed authentications
   - Review sync logs regularly

4. **Access Control:**
   - Limit who can create/edit integrations
   - Use role-based access control
   - Platform-owned connections are managed by superusers, Django staff and technicians whose global role grants `integrations_configure` (see the table at the top)
   - Document integration ownership

---

See also: [Connected Applications](CONNECTED_APPLICATIONS.md) for Agit8or Connect and Quick Connect, which are separate from the provider integrations on this page.
