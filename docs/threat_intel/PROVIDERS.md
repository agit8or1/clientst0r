# Phase 119 — provider capability matrix

This matrix is seeded from the code at `dev/tea-118` 622b651fe (2026-12-12). It records what Clientst0r really does
today. Phase 119 agents update their own rows in the same commit as their code. After 119.4 lands, the
`CapabilityDeclaration` rows and the settings page "Integration capabilities" are generated from the same data, so
the page and this file never disagree.

**Status vocabulary** (spec section 4). A provider may hold several statuses, for example
"Partially implemented · Fixture tested".

| Status | Means |
|---|---|
| Fully implemented | Working code covers every capability the vendor's API offers for this module. |
| Partially implemented | Working code covers some capabilities. The row lists which. |
| Import supported | A file import exists for this vendor's export format. |
| Generic connector supported | Usable today only through a generic path: the webhook in Clientst0r's own format, the SIEM receiver, or the 119.20 / 119.21 generic builder once built. |
| Fixture tested | Automated tests with fake responses, mocks or recorded fixtures. |
| Live tested | A recorded manual verification (date, by, note) against a real vendor instance, in `docs/feature-inventory.json`. |
| Requires additional licensing | The vendor API needs a paid tier, add-on or partner programme. Only claimed with a cited source. |
| Planned | A Phase 119 id is assigned. Nothing works yet. |
| Unsupported | No code and no plan. |

**Live testing.** No vendor in this codebase is live tested by the definition above. The feature inventory holds 87
manual verifications, none of them against a vendor API. The one real two-application test is Rem0te
(`.github/workflows/cross-peer-e2e.yml`): Clientst0r against a real Rem0te build over the signed ticket-rmm-v1
contract. Its new matrix legs have not yet run in GitHub Actions (feature 117.17). It is listed below as
"cross-application CI", not as live tested.

**Vendor API facts.** Nothing below states a vendor API endpoint, licensing tier or permission that the code does
not already use, unless a URL is cited. Every other "could provide" claim is marked **API not verified**. 119.23-119.26
agents must check the official vendor documentation and cite it before they build.

**Capability keys** (spec section 3; the 119.4 vocabulary):
`customers` (customer inventory), `devices` (device inventory), `hardware`, `os`, `software`, `software_versions`,
`firmware`, `patch_status`, `missing_updates`, `installed_updates`, `vuln_findings`, `external_services`,
`firewalls`, `firewall_config`, `network_controls`, `vpn_config`, `endpoint_protection`, `identity_protection`,
`mfa`, `backup`, `security_alerts`, `incidents`, `dns_filtering`, `web_filtering`, `email_protection`,
`cloud_apps`, `device_compliance`, `certificates`, `eol`.

**Shared RMM storage.** `integrations/models.py`:
- `RMMConnection`: sealed credentials, with toggles `sync_devices` / `sync_alerts` / `sync_software` / `sync_services`.
- `RMMDevice`: manufacturer, model, serial, `os_type`, `os_version`, hostname, IP, MAC, client and site, online,
  `last_seen`, `raw_data`.
- `RMMAlert`, `RMMSoftware` (name, version, vendor, install_date) and `RMMDeviceSnapshot` (services, Tactical only).

Patch and antivirus facts are not columns. They come out of `raw_data` through the maps in
`integrations/rmm_fields.py` (`PATCH_SOURCE`, `UNSUPPORTED`). Sync runs through `integrations/sync.py` and the
scheduler task `rmm_sync`.

RMM tests use fake responses:
- `integrations/tests_rmm_association.py`: `NinjaOneAdapterTests`, `DattoAdapterTests`, `AteraAdapterTests`,
  `AutomateAdapterTests`, `TacticalAdapterTests`, `Rem0teAdapterTests`.
- `tests_rmm_data.py`, `tests_rmm_software_sync.py`.

## RMM platforms

| Vendor | Code (path) | Stored locally today | Capabilities available now | Could add (id) | Status |
|---|---|---|---|---|---|
| NinjaOne | `integrations/providers/rmm/ninjaone.py` (Bearer `access_token`; no token acquisition or refresh, roadmap 63.20 not started) | RMMDevice (OS, hardware), RMMAlert, RMMSoftware; `os.needsReboot` in raw_data | customers, devices, hardware, os, software, software_versions, security_alerts; patch_status: reboot-needed only | patch installs and missing updates, AV state: **API not verified** (119.24) | Partially implemented · Fixture tested |
| Datto RMM | `integrations/providers/rmm/datto.py` (API key + secret) | devices, alerts, software (`/audit/device/{id}/software`), `raw_data.patchManagement`, `raw_data.antivirus` (the only stored per-device AV state) | customers, devices, hardware, os, software, software_versions, patch_status (counts), endpoint_protection (product + status), security_alerts | missing / installed update list: **API not verified** (119.24) | Partially implemented · Fixture tested |
| ConnectWise Automate | `integrations/providers/rmm/connectwise_automate.py` (Basic, optional ClientId) | Computers, clients, locations, alerts, software; `IsRebootNeeded`, `WindowsUpdateDate` | customers, devices, os, software, software_versions, security_alerts; patch_status: last update date only | patch detail: **API not verified** | Partially implemented · Fixture tested |
| ConnectWise RMM | `integrations/providers/rmm/connectwise_rmm.py` (OAuth client credentials; 63.30, v3.17.909) | RMMDevice (OS, hardware), RMMSoftware; no alerts (the platform API has no alert list) | customers, devices, hardware, os, software through the shared RMM collector | patch and protection facts (119.24) | Implemented · Fixture tested (not verified against a live tenant) |
| Atera | `integrations/providers/rmm/atera.py` (X-API-KEY) | agents, alerts, software; `LastPatchManagementReceived` | customers, devices, os, software, software_versions, security_alerts | patch detail: **API not verified** | Partially implemented · Fixture tested |
| Syncro | `integrations/providers/rmm/syncro_rmm.py` (RMM, 63.26 partial, v3.17.909) beside `integrations/providers/syncro.py` (PSA) | RMMDevice (serial, online state; OS and hardware only where the undocumented agent data carries them), RMMAlert, RMMSoftware | customers, devices, software, security_alerts through the shared RMM collector; OS and hardware partial | patch facts (119.24) | Partially implemented · Fixture tested (not verified against a live tenant) |
| N-able N-central | `integrations/providers/rmm/nable_ncentral.py` (User-API JWT exchanged for access tokens; 63.27, v3.17.909) | RMMDevice (OS, device class), RMMAlert (active issues) | customers, devices, os, security_alerts through the shared RMM collector; no software list | software and patch facts (119.24) | Implemented · Fixture tested (not verified against a live tenant) |
| N-able N-sight | `integrations/providers/rmm/nable_nsight.py` (Data Extraction API key; 63.28, v3.17.909) | RMMDevice (OS, hardware, serial), RMMAlert (failing checks, offline devices) | customers, devices, hardware, os, security_alerts through the shared RMM collector; no software list | software and patch facts (119.24) | Implemented · Fixture tested (not verified against a live tenant) |
| Tactical RMM | `integrations/providers/rmm/tactical_rmm.py` (X-API-KEY) | agents, WMI hardware, alerts, software, Windows services; `needs_reboot`, `has_patches_pending`, `patches_last_installed` | customers, devices, hardware, os, software, software_versions, patch_status (pending flag, last install), security_alerts | missing update list: **API not verified** | Partially implemented · Fixture tested |
| Kaseya VSA | `integrations/providers/rmm/kaseya_vsa.py` (VSA 10 third-party token; 63.29, v3.17.909); `integrations/providers/kaseya.py` stays the Kaseya BMS PSA | RMMDevice (OS, hardware, serial), RMMAlert (first 1,000 devices per sync), RMMSoftware | customers, devices, hardware, os, software, security_alerts through the shared RMM collector | patch facts (119.24) | Implemented · Fixture tested (not verified against a live tenant) |
| Pulseway | `integrations/providers/rmm/pulseway.py` (REST API v3 token; 63.31, v3.17.909) | RMMDevice (OS, hardware, serial), RMMAlert (notifications), RMMSoftware | customers, devices, hardware, os, software, security_alerts through the shared RMM collector | patch facts (119.24) | Implemented · Fixture tested (not verified against a live tenant) |
| MeshCentral | `integrations/providers/rmm/meshcentral.py` (login token over the control WebSocket; 63.32, v3.17.909) | RMMDevice (OS, device type, address); no alerts or software | customers (device groups), devices, os through the shared RMM collector | — | Implemented · Fixture tested (not verified against a live tenant) |
| Action1 | name match only | — | — | — | Unsupported → Generic connector planned |
| ManageEngine Endpoint Central | none | — | — | — | Unsupported → Generic connector planned |
| Level.io | none | — | — | — | Unsupported → Generic connector planned |
| Rem0te | inventory: `integrations/providers/rmm/rem0te.py` (Bearer `rk_` key, `computers:read`); protocol: `integrations/rem0te/` (Ed25519-signed requests and events, delegation tokens, optional client certificate) | computers (id, hostname, IP, MAC, osVersion, online, lastSeen); alerts by signed push into `psa_ai.Rem0teAlertEvent`; REBOOT_PENDING carries `patch_summary` | devices, os, security_alerts, patch_status (reboot summary) | software inventory, security findings: the proposed `security_findings_v1` contract capability is **not agreed** (sec_spec P0) → 119.26, contract-gated | Partially implemented · Fixture tested · cross-application CI (not live tested) |
| Other RMM platforms | — | — | — | generic import / REST connector (119.20 / 119.21) | Generic connector planned |

## Firewalls and network management

| Vendor | Code (path) | Stored today | Capabilities now | Could add (id) | Status |
|---|---|---|---|---|---|
| Fortinet FortiGate | `netconfig/adapters.py` `FortiOSAdapter` (SSH, vault credential, host-key pinning `netconfig/hostkeys.py`); also a `security_alerts` webhook choice | `netconfig.ConfigBackup` (running config, `firmware_version`, drift), firmware history | firewalls, firmware, firewall_config (raw text), security_alerts (generic webhook) | parsed policy observations from the stored config, read-only REST: **API not verified** (119.25) | Partially implemented · Fixture tested (mock SSH: `netconfig/tests.py` AdapterTests, CollectorTests, FirmwareHistoryTests) |
| Fortinet FortiManager | none | — | — | read-only JSON-RPC: **API not verified** (119.25) | Unsupported → Planned (119.25, needs verification) |
| SonicWall | `security_alerts` choice + generic webhook | SecurityAlert | security_alerts (generic) | firmware via SSH collector or API: **API not verified** | Generic connector supported |
| SonicWall NSM | none | — | — | **API not verified** | Unsupported |
| Sophos Firewall / Sophos Central | choice + webhook (Sophos XG firewall category; Sophos Central endpoint category) | SecurityAlert | security_alerts (generic) | **API not verified** | Generic connector supported |
| Palo Alto / Panorama | choice + webhook (firewall); Panorama none | SecurityAlert | security_alerts (generic) | **API not verified** | Generic connector supported (firewall); Panorama Unsupported |
| WatchGuard | hardware catalog only (`hardware/catalog_import.py`) | rack artwork | — | **API not verified** | Unsupported |
| Cisco Meraki | choice + webhook (Meraki MX) | SecurityAlert | security_alerts (generic) | Dashboard API devices / firmware: **API not verified** (119.25) | Generic connector supported |
| Cisco security platforms (IOS / IOS-XE / ASA) | `netconfig/adapters.py` `CiscoIOSAdapter`, `CiscoASAAdapter` (SSH) | config, firmware | firewalls, firmware, firewall_config (raw) | — | Partially implemented · Fixture tested |
| Check Point | regex mention only (`contracts/tracking.py` link scanner) | — | — | **API not verified** | Unsupported |
| Ubiquiti UniFi | `integrations/providers/unifi.py`, `integrations/network_assets.py` (X-API-Key; optional legacy session) | `UnifiConnection.cached_data`, creates `assets.Asset` (MAC, serial, model, firmware into `os_version`), WLANs, VLANs, zones | devices, hardware, firmware, network_controls (VLANs, zones, WLANs) | — | Partially implemented · Fixture tested (`integrations/tests_unifi_sync_health.py`) |
| TP-Link Omada | `integrations/providers/omada.py` (session + CSRF) | `OmadaConnection`, sites, devices (type, firmwareVersion) → Asset | devices, hardware, firmware | — | Partially implemented · **no client tests** (only SSRF / authz / ownership tests) |
| MikroTik | `netconfig/adapters.py` `MikroTikAdapter` (SSH `/export`, `/system resource print`) | config, firmware | firewalls, firmware, firewall_config (raw) | — | Partially implemented · Fixture tested |
| pfSense | choice + webhook | SecurityAlert | security_alerts (generic) | config / version: **API not verified** | Generic connector supported |
| OPNsense | help text only (`hardware/models.py`) | — | — | **API not verified** | Unsupported |
| OPNMGR | none (planned label in `threat_exposure/adapters/__init__.py` SECTION_18) | — | — | firewall inventory and firmware through an Agit8or Connect capability, contract-gated (119.26) | Planned (blocked on contract) |
| Other (Arista EOS, Juniper Junos, HP/Aruba ProCurve, generic SSH; Grandstream GWN) | `netconfig/adapters.py`; `integrations/providers/grandstream.py` | config + firmware; Grandstream networks / APs firmware | firewalls / network devices, firmware | — | Partially implemented · Fixture tested (netconfig); Grandstream no client tests |

## Endpoint security

All of these except Datto RMM antivirus state and Microsoft 365 Graph alerts arrive only through the generic signed
webhook, in Clientst0r's own JSON format (`security_alerts/models.py` `SecurityVendorConnection`, inbound token
stored as HMAC plus an encrypted shared secret). `security_alerts/capabilities.py` already refuses to claim API
polling for vendors without an adapter. EDR product names are also matched against RMM software lists
(`threat_exposure/coverage/prefill_endpoint.py` `EDR_PRODUCTS`), which yields "installed" protection evidence.

| Vendor | Code | Stored | Capabilities now | Could add (id) | Status |
|---|---|---|---|---|---|
| SentinelOne | choice + webhook; RMM software match | SecurityAlert | security_alerts (generic), endpoint_protection (installed, via RMM software) | per-agent status and applications: **API not verified** (119.24) | Generic connector supported · Fixture tested (`security_alerts/tests.py` WebhookReceiverTests) |
| Microsoft Defender (for Endpoint) | `security_alerts/adapters/defender.py`: alert polling from the Defender for Endpoint API (`GET /api/alerts`) and isolation requests with read-back (84.5, 86.2; v3.17.926, fixture tested, not live tested); Defender alerts are also fetched by the M365 Graph sync (`/security/alerts_v2`, below) | SecurityAlert (webhook); M365 `cached_data` alerts | security_alerts | device protection and software inventory: **API not verified** (119.24) | Fully implemented for alerts (fixture tests `security_alerts/tests_defender.py`) · partially via Microsoft 365 |
| CrowdStrike | choice + webhook; RMM match | SecurityAlert | security_alerts (generic), endpoint_protection (installed) | **API not verified** | Generic connector supported |
| Huntress | choice + webhook; RMM match | as above | as above | **API not verified** | Generic connector supported |
| ThreatLocker | choice + webhook; RMM match | as above | as above | **API not verified** | Generic connector supported |
| Sophos (endpoint) | choice + webhook; RMM match | as above | as above | **API not verified** | Generic connector supported |
| Bitdefender (GravityZone) | choice + webhook; RMM match | as above | as above | **API not verified** | Generic connector supported |
| ESET | choice + webhook; RMM match | as above | as above | **API not verified** | Generic connector supported |
| Malwarebytes | choice + webhook; RMM match | as above | as above | **API not verified** | Generic connector supported |
| Webroot | choice + webhook; RMM match | as above | as above | **API not verified** | Generic connector supported |
| Other EDR / MDR / XDR | generic webhook, SIEM receiver | SecurityAlert | security_alerts | generic REST connector (119.21) | Generic connector supported |

## Identity, cloud and device management

| Vendor | Code | Stored | Capabilities now | Could add (id) | Status |
|---|---|---|---|---|---|
| Microsoft 365 | `integrations/providers/m365.py` (OAuth2 client credentials; SecurityAlert.Read.All, Directory.Read.All, Reports.Read.All) → `M365Connection.cached_data`; `threat_exposure.SecureScoreRecord` | users, licences, roles, conditional access policies, Secure Score, Entra devices (isCompliant), Defender alerts `/security/alerts_v2`, mailbox / OneDrive / SharePoint usage, teams, sites | customers (tenant), identity_protection (CA), mfa (derived from CA policies only), device_compliance (Entra), security_alerts, cloud_apps (usage) | per-user authentication methods, service health / incidents: **API not verified** (119.24). **Full sync is manual only** (POST `m365_sync`); licences are scheduled (`sync_licenses`), so the security data goes stale unless someone clicks sync: a scheduling gap 119.24 closes | Partially implemented · Fixture tested (`integrations/tests.py` M365DefenderAlert403Tests, `licensing/tests.py` M365SyncTests) |
| Microsoft Entra | as Microsoft 365 | CA policies, devices | identity_protection, mfa (derived), device_compliance | sign-in risk: **API not verified** | Partially implemented · Fixture tested |
| Microsoft Intune | `mdm/providers/intune.py` (Graph, DeviceManagementManagedDevices.Read.All) → `mdm.MdmDevice` | managed devices: OS, version, model, serial, enrollment, last check-in, complianceState, isEncrypted, jailbroken, user | devices, hardware, os, device_compliance | detected apps (software inventory): the provider notes that apps are not supported; **API not verified** (119.24) | Partially implemented · Fixture tested (`mdm/tests.py` IntuneProviderTests) |
| Microsoft Defender for Cloud | none | — | — | **API not verified** | Unsupported |
| Google Workspace | `licensing/google_workspace.py` (service account JWT, domain-wide delegation, `apps.licensing` scope) | licence assignments only | customers (licences) | users / 2-step verification / devices: roadmap 109.4 not started; **API not verified** | Partially implemented (licences) · Fixture tested |
| Okta | none (documentation record only) | — | — | **API not verified** | Unsupported → Generic connector planned |
| Duo | none | — | — | **API not verified** | Unsupported → Generic connector planned |
| JumpCloud | none | — | — | **API not verified** | Unsupported → Generic connector planned |
| Jamf Pro / Kandji / Apple Business Manager / Android Enterprise (other MDM) | `mdm/providers/{jamf,kandji,abm,android}.py` (GET only) | Jamf: inventory, OS, FileVault, apps; Kandji: devices, FileVault, compliance; ABM: assignment; Android: devices, encryption, apps | devices, os, device_compliance, software (Jamf, Android) | — | Partially implemented · Fixture tested (`mdm/tests.py` JamfKandjiProviderTests, AppleAndroidProviderTests) |

## Backup and disaster recovery

| Vendor | Code | Stored | Capabilities now | Could add (id) | Status |
|---|---|---|---|---|---|
| Veeam (Backup & Replication) | `backup_monitoring/providers/veeam.py` (OAuth2 password grant, Backup Viewer) | `BackupConnection`, `BackupJob`, `BackupRun`, `BackupRepository`, `ProtectedSystem`, server info | backup, software_versions (server version in server info) | Veeam product version as an `InventoryObservation` for Veeam advisories (119.24): uses stored server info | Partially implemented · Fixture tested (`backup_monitoring/tests_coverage.py` VeeamProviderTests) |
| Datto (backup) | none (marked planned in a comment in `backup_monitoring/providers/__init__.py`) | — | — | **API not verified** | Unsupported |
| Acronis | none (planned comment) | — | — | **API not verified** | Unsupported |
| Cove | none (planned comment) | — | — | **API not verified** | Unsupported |
| Dropsuite | none | — | — | **API not verified** | Unsupported |
| Synology | hardware catalog only | — | — | **API not verified** | Unsupported |
| Other: Proxmox Backup Server, Comet, restic / Borg / Kopia (signed push) | `backup_monitoring/providers/{pbs,comet,push}.py`, `ingest.py` (HMAC `X-Backup-Signature`) | jobs, datastores, verification, restores | backup | product versions where stored (119.24) | Partially implemented · Fixture tested |

## Email, DNS and web security

| Vendor | Code | Status |
|---|---|---|
| Check Point (email) | regex mention only | Unsupported |
| Microsoft Defender for Office 365 | Defender alerts through the Microsoft 365 Graph sync only (no policy data) | Partially implemented (alerts) · Fixture tested |
| Proofpoint | regex mention only | Unsupported |
| Mimecast | regex mention only | Unsupported |
| Barracuda | regex mention only | Unsupported |
| Cloudflare | text value only (`dns_host`) | Unsupported |
| Cisco Umbrella | none | Unsupported |
| DNSFilter | none | Unsupported |
| dope.security | none | Unsupported |
| Other SWG / DNS / email / DLP | the Customer 360 security profile (documented state) and the generic webhook | Generic connector supported |

Every vendor in this group can only become "Planned" after its official API is checked and cited. For now they are
reachable only through the generic import and REST builders (119.20 / 119.21). Email protection evidence today comes
from Clientst0r's own DNS checks (SPF, DKIM, DMARC, MTA-STS, DNSSEC; `customer360.CustomerDomain`).

## Vulnerability and security management

| Vendor | Code | Could add (id) | Status |
|---|---|---|---|
| Tenable | none | Nessus v2 (.nessus) and Nessus / Tenable CSV export file import (119.23, synthetic fixtures); **API not verified** | Import (fixture tested) |
| Qualys | none | CSV scan report import through a built-in template (119.23, synthetic fixtures); XML report and **API not verified** | Import (fixture tested) |
| Rapid7 | none | CSV export import through a built-in template (119.23, synthetic fixtures); XML export and **API not verified** | Import (fixture tested) |
| Greenbone | none | report XML import (119.23, synthetic fixtures); **API not verified** | Import (fixture tested) |
| Microsoft Defender Vulnerability Management | none | software inventory / vulnerabilities through Graph or Defender API: **API not verified** (119.24); likely licensing-dependent (not claimed without a source) | Unsupported → Planned after verification |
| Existing SIEM and SOC integrations | `security_alerts/models.py` `SIEMWebhookEndpoint` (CEF, JSON, syslog; endpoint token) | used as incident / alert evidence (118.13); generic connector source (119.21) | Generic connector supported · Fixture tested (`SIEMParserTests`, `SIEMWebhookReceiverTests`) |
| Existing security vendor webhooks | `SecurityVendorConnection` (above) | — | Generic connector supported · Fixture tested |
| `assets.Vulnerability` (manual CVE records) | `assets/models.py`; copied into the advisory store by 118.25 | stays a manual source; never a feed target (AUDIT bug B2) | Partially implemented (manual) · Fixture tested (`assets/tests.py`) |

## Infrastructure and monitoring

| Vendor | Code | Status |
|---|---|---|
| VMware | text only (NinjaOne node class mapping `VMWARE_VM_HOST/GUEST`) | Unsupported. Host / guest flags are available from NinjaOne raw data (119.5 can read them). |
| Proxmox (VE) | none (only Proxmox Backup Server, above) | Unsupported |
| Hyper-V | text only | Unsupported |
| Synology | hardware catalog only | Unsupported |
| QNAP | hardware catalog only | Unsupported |
| Zabbix | knowledge-base seed text only | Unsupported → Generic connector planned |
| PRTG | knowledge-base seed text only | Unsupported → Generic connector planned |
| m0nitor | planned entry in `connect/catalog.py` and SECTION_18 | Planned (119.26, contract-gated) |
| Clientst0r's own monitors | `monitoring.WebsiteMonitor` (certificates), `monitoring.Expiration`, WAN checks | Fully implemented for certificates · Fixture tested (existing tests) |

## PSA (ticketing destinations, not intelligence sources)

ConnectWise Manage, Autotask, HaloPSA, Kaseya BMS, Syncro, Freshservice, Zendesk, ITFlow, RangerMSP and Alga are
implemented in `integrations/providers/` and `integrations/providers/psa/`. They store companies, contacts and
tickets, and no security data. 118.17 skips Clientst0r ticket creation for customers that use an external PSA;
119.18 keeps that rule. Freshservice and RangerMSP have no tests (found by the audit).

## Imports that exist today

`imports/`: IT Glue, Hudu, MagicPlan, CSV / XLSX asset and inventory imports, the ITFlow export bundle. There is
**no** vulnerability scan, SARIF, CycloneDX or Nessus import, and no generic field-mapping builder for threat data
(119.20 / 119.23).

## Backlog / not verifiable (needs credentials, licensing or an unavailable API)

| Item | Why it is blocked | What is done instead |
|---|---|---|
| Live testing of every existing integration above | no vendor sandbox credentials in this environment; the owner's rule is "test locally, no VMs" | fixture tests; each feature-inventory entry keeps `readiness_gap` "not live tested" |
| NinjaOne token acquisition and refresh (63.20) | needs a NinjaOne tenant | data from an expired token reads stale (never healthy) |
| Native APIs for SentinelOne, CrowdStrike, Huntress, ThreatLocker, Sophos Central, Bitdefender, ESET, Malwarebytes, Webroot | vendor API documentation is often behind a partner login; tenant credentials needed | generic webhook (today) and generic REST connector (119.21) |
| FortiManager, SonicWall NSM, Panorama, Meraki, WatchGuard, Check Point, OPNsense / pfSense APIs | API to verify; device credentials needed | netconfig SSH collector (FortiGate, Cisco, MikroTik) and generic connector |
| Okta, Duo, JumpCloud, Google Workspace security data | API to verify; tenant needed | Customer 360 documentation, generic connector |
| Datto backup, Acronis, Cove, Dropsuite, Synology | API to verify; credentials | backup monitoring push receiver, generic connector |
| Proofpoint, Mimecast, Barracuda, Cloudflare, Umbrella, DNSFilter, dope.security | API to verify; credentials | Customer 360 documented profile, generic connector |
| Tenable / Qualys / Rapid7 / Greenbone APIs | credentials and possibly licensing | file import of exports (119.23), fixture tested with synthetic files |
| Defender Vulnerability Management, Defender for Cloud | licensing-dependent (to be verified) | none until verified |
| VMware, Proxmox VE, Hyper-V, Zabbix, PRTG | API to verify; instance needed | generic connector, RMM host flags |
| Rem0te `security_findings_v1`, OPNMGR, m0nitor | contract capability not agreed (sec_spec P0: never activate proposed contract features without agreement) | proposal in `INTEGRATION_COORDINATION.md`; Rem0te inventory and alerts keep working |
