# Phase 119 — requirement checklist

One row per individually testable requirement of the owner specification (`REQUIREMENTS.md`, sections 2-27),
with the Phase 119 roadmap id that delivers it. Agents update only their own rows, in the same commit as the code:
`planned`, `partial vX — what is missing`, or `done vX` (done only with code and tests; fixture-tested and
live-tested are told apart in the note). Section 1 (review) is AUDIT.md; sections 28-29 (documentation and
process) are owned by 119.1 / 119.30 and checked by every id.

Status values: **planned** · **partial** · **done**. Every row starts **planned**.

## 2. Fundamental Product Requirement

| # | Group | Requirement | Id | Status | Note |
|---|---|---|---|---|---|
| 2.01 |  | clientst0r must work independently of any specific RMM, firewall management platform, EDR, security provider, monitoring system, backup platform or other application. | 119.4 | partial v3.17.NEXT | registry and client are vendor independent; acceptance per stack is 119.30 |
| 2.02 |  | An MSP may use any combination of products. | 119.4 | partial v3.17.NEXT | several providers per customer declared and discovered; inventory consolidation 119.5 |
| 2.03 | MSP A | MSP A stack (NinjaOne, SentinelOne, FortiManager, Microsoft 365, Veeam) can use threat intelligence and customer impact assessment | 119.30 | partial v3.17.NEXT | NinjaOne path in the acceptance fixture; SentinelOne, FortiManager, Microsoft 365 and Veeam inventory not covered |
| 2.04 | MSP B | MSP B stack (Datto RMM, CrowdStrike, SonicWall, Google Workspace, Datto Backup) can use threat intelligence and customer impact assessment | 119.30 | partial v3.17.NEXT | Datto RMM path in the acceptance fixture; CrowdStrike, SonicWall, Google Workspace and Datto Backup not covered |
| 2.05 | MSP C | MSP C stack (rem0te, OPNMGR, m0nitor, Microsoft Defender, Proxmox) can use threat intelligence and customer impact assessment | 119.30 | partial v3.17.NEXT | Rem0te path in the acceptance fixture; OPNMGR and m0nitor need the Connect capability (119.26) |
| 2.06 | MSP D | MSP D stack (No RMM, No firewall management integration, Manually documented Customer 360 information, Imported asset inventory) can use threat intelligence and customer impact assessment | 119.5 | done v3.17.NEXT | documentation, manual facts and generic imports write the same inventory; no integration needed |
| 2.07 |  | All four environments must be capable of using the threat intelligence and customer impact assessment functionality. | 119.4 | partial v3.17.NEXT | registry ready for all four stacks; acceptance 119.30 |
| 2.08 |  | Different customers belonging to the same MSP may also use completely different technology stacks. | 119.4 | partial v3.17.NEXT | per-connection declarations supported; inventory writers 119.5 |
| 2.09 |  | Do not require any Agit8or product. | 119.4 | done v3.17.NEXT | nothing in the registry, client or pages needs an Agit8or product; Rem0te / OPNMGR / m0nitor are optional rows |
| 2.10 |  | Support rem0te, OPNMGR, m0nitor and Agit8or Connect as optional first-class integrations using the same normalized data model and capability requirements as third-party integrations. | 119.26 | planned |  |
| 2.11 |  | The system must automatically consume relevant information from ALL enabled, authorized and available sources. | 119.5 | partial v3.17.NEXT | every stored source with a writer is read on the scheduler; patch / protection / backup versions 119.24, firewall APIs 119.25 |

## 3. Universal Integration And Data Source Engine

| # | Group | Requirement | Id | Status | Note |
|---|---|---|---|---|---|
| 3.01 |  | Implement a standardized, extensible integration adapter architecture. | 119.4 | done v3.17.NEXT | `sources/connector.FeedConnector` over `feeds.base.FeedFetcher`; `sources/registry` (fixture tested) |
| 3.02 |  | Every integration must declare its actual capabilities. | 119.4 | done v3.17.NEXT | `CapabilityDeclaration` rows from `sources/capabilities.py` and `adapters.ADAPTER_CAPABILITIES`; page `settings/capabilities/` |
| 3.03 | Examples of capabilities | Customer inventory | 119.4 | done v3.17.NEXT | capability key of `models.sources.CAPABILITIES`; each provider declares it only where supplied (`sources/capabilities.py`, fixture tested `test_ti_sources::CapabilityTests`) |
| 3.04 | Examples of capabilities | Device inventory | 119.4 | done v3.17.NEXT | capability key of `models.sources.CAPABILITIES`; each provider declares it only where supplied (`sources/capabilities.py`, fixture tested `test_ti_sources::CapabilityTests`) |
| 3.05 | Examples of capabilities | Hardware inventory | 119.4 | done v3.17.NEXT | capability key of `models.sources.CAPABILITIES`; each provider declares it only where supplied (`sources/capabilities.py`, fixture tested `test_ti_sources::CapabilityTests`) |
| 3.06 | Examples of capabilities | Operating system inventory | 119.4 | done v3.17.NEXT | capability key of `models.sources.CAPABILITIES`; each provider declares it only where supplied (`sources/capabilities.py`, fixture tested `test_ti_sources::CapabilityTests`) |
| 3.07 | Examples of capabilities | Installed software | 119.4 | done v3.17.NEXT | capability key of `models.sources.CAPABILITIES`; each provider declares it only where supplied (`sources/capabilities.py`, fixture tested `test_ti_sources::CapabilityTests`) |
| 3.08 | Examples of capabilities | Software versions | 119.4 | done v3.17.NEXT | capability key of `models.sources.CAPABILITIES`; each provider declares it only where supplied (`sources/capabilities.py`, fixture tested `test_ti_sources::CapabilityTests`) |
| 3.09 | Examples of capabilities | Firmware versions | 119.4 | done v3.17.NEXT | capability key of `models.sources.CAPABILITIES`; each provider declares it only where supplied (`sources/capabilities.py`, fixture tested `test_ti_sources::CapabilityTests`) |
| 3.10 | Examples of capabilities | Patch status | 119.4 | done v3.17.NEXT | capability key of `models.sources.CAPABILITIES`; each provider declares it only where supplied (`sources/capabilities.py`, fixture tested `test_ti_sources::CapabilityTests`) |
| 3.11 | Examples of capabilities | Missing security updates | 119.4 | done v3.17.NEXT | capability key of `models.sources.CAPABILITIES`; each provider declares it only where supplied (`sources/capabilities.py`, fixture tested `test_ti_sources::CapabilityTests`) |
| 3.12 | Examples of capabilities | Installed security updates | 119.4 | done v3.17.NEXT | capability key of `models.sources.CAPABILITIES`; each provider declares it only where supplied (`sources/capabilities.py`, fixture tested `test_ti_sources::CapabilityTests`) |
| 3.13 | Examples of capabilities | Vulnerability findings | 119.4 | done v3.17.NEXT | capability key of `models.sources.CAPABILITIES`; each provider declares it only where supplied (`sources/capabilities.py`, fixture tested `test_ti_sources::CapabilityTests`) |
| 3.14 | Examples of capabilities | External service inventory | 119.4 | done v3.17.NEXT | capability key of `models.sources.CAPABILITIES`; each provider declares it only where supplied (`sources/capabilities.py`, fixture tested `test_ti_sources::CapabilityTests`) |
| 3.15 | Examples of capabilities | Firewall inventory | 119.4 | done v3.17.NEXT | capability key of `models.sources.CAPABILITIES`; each provider declares it only where supplied (`sources/capabilities.py`, fixture tested `test_ti_sources::CapabilityTests`) |
| 3.16 | Examples of capabilities | Firewall configuration observations | 119.4 | done v3.17.NEXT | capability key of `models.sources.CAPABILITIES`; each provider declares it only where supplied (`sources/capabilities.py`, fixture tested `test_ti_sources::CapabilityTests`) |
| 3.17 | Examples of capabilities | Network security controls | 119.4 | done v3.17.NEXT | capability key of `models.sources.CAPABILITIES`; each provider declares it only where supplied (`sources/capabilities.py`, fixture tested `test_ti_sources::CapabilityTests`) |
| 3.18 | Examples of capabilities | VPN configuration observations | 119.4 | done v3.17.NEXT | capability key of `models.sources.CAPABILITIES`; each provider declares it only where supplied (`sources/capabilities.py`, fixture tested `test_ti_sources::CapabilityTests`) |
| 3.19 | Examples of capabilities | Endpoint protection status | 119.4 | done v3.17.NEXT | capability key of `models.sources.CAPABILITIES`; each provider declares it only where supplied (`sources/capabilities.py`, fixture tested `test_ti_sources::CapabilityTests`) |
| 3.20 | Examples of capabilities | Identity protection | 119.4 | done v3.17.NEXT | capability key of `models.sources.CAPABILITIES`; each provider declares it only where supplied (`sources/capabilities.py`, fixture tested `test_ti_sources::CapabilityTests`) |
| 3.21 | Examples of capabilities | MFA coverage | 119.4 | done v3.17.NEXT | capability key of `models.sources.CAPABILITIES`; each provider declares it only where supplied (`sources/capabilities.py`, fixture tested `test_ti_sources::CapabilityTests`) |
| 3.22 | Examples of capabilities | Backup protection | 119.4 | done v3.17.NEXT | capability key of `models.sources.CAPABILITIES`; each provider declares it only where supplied (`sources/capabilities.py`, fixture tested `test_ti_sources::CapabilityTests`) |
| 3.23 | Examples of capabilities | Security alerts | 119.4 | done v3.17.NEXT | capability key of `models.sources.CAPABILITIES`; each provider declares it only where supplied (`sources/capabilities.py`, fixture tested `test_ti_sources::CapabilityTests`) |
| 3.24 | Examples of capabilities | Active incidents | 119.4 | done v3.17.NEXT | capability key of `models.sources.CAPABILITIES`; each provider declares it only where supplied (`sources/capabilities.py`, fixture tested `test_ti_sources::CapabilityTests`) |
| 3.25 | Examples of capabilities | DNS filtering | 119.4 | done v3.17.NEXT | capability key of `models.sources.CAPABILITIES`; each provider declares it only where supplied (`sources/capabilities.py`, fixture tested `test_ti_sources::CapabilityTests`) |
| 3.26 | Examples of capabilities | Web filtering | 119.4 | done v3.17.NEXT | capability key of `models.sources.CAPABILITIES`; each provider declares it only where supplied (`sources/capabilities.py`, fixture tested `test_ti_sources::CapabilityTests`) |
| 3.27 | Examples of capabilities | Email protection | 119.4 | done v3.17.NEXT | capability key of `models.sources.CAPABILITIES`; each provider declares it only where supplied (`sources/capabilities.py`, fixture tested `test_ti_sources::CapabilityTests`) |
| 3.28 | Examples of capabilities | Cloud applications | 119.4 | done v3.17.NEXT | capability key of `models.sources.CAPABILITIES`; each provider declares it only where supplied (`sources/capabilities.py`, fixture tested `test_ti_sources::CapabilityTests`) |
| 3.29 | Examples of capabilities | Device compliance | 119.4 | done v3.17.NEXT | capability key of `models.sources.CAPABILITIES`; each provider declares it only where supplied (`sources/capabilities.py`, fixture tested `test_ti_sources::CapabilityTests`) |
| 3.30 | Examples of capabilities | Certificate inventory | 119.4 | done v3.17.NEXT | capability key of `models.sources.CAPABILITIES`; each provider declares it only where supplied (`sources/capabilities.py`, fixture tested `test_ti_sources::CapabilityTests`) |
| 3.31 | Examples of capabilities | End-of-life information | 119.4 | done v3.17.NEXT | capability key of `models.sources.CAPABILITIES`; each provider declares it only where supplied (`sources/capabilities.py`, fixture tested `test_ti_sources::CapabilityTests`) |
| 3.32 |  | Do not assume every provider supplies every capability. | 119.4 | done v3.17.NEXT | per-capability rows; no default "supports everything" |
| 3.33 |  | Automatically discover and reuse existing enabled clientst0r connections and locally synchronized information. | 119.4 | partial v3.17.NEXT | existing connections discovered and counted (`discover_connections`); per-connection writers and schedules 119.5 |
| 3.34 |  | Avoid requiring administrators to enter the same credentials or configure the same integration multiple times. | 119.4 | partial v3.17.NEXT | existing connections and credentials reused (no second credential entry); inventory writers 119.5 |
| 3.35 |  | Create a central integration capability registry. | 119.4 | done v3.17.NEXT | `settings/capabilities/` (declared / fixture tested / live tested) |
| 3.36 |  | Allow additional adapters to be added without rewriting the threat assessment or intelligence engine. | 119.4 | done v3.17.NEXT | `registry.register_fetcher`, `register_sink`, `adapters.register` (capabilities by data) |
| 3.37 |  | Support multiple providers simultaneously for the same customer. | 119.4 | partial v3.17.NEXT | several providers per customer declared; consolidation 119.5 |
| 3.38 |  | Support multiple connections to the same provider. | 119.4 | partial v3.17.NEXT | per-connection declarations (model) and discovery counts; writers 119.5 |
| 3.39 |  | Support both MSP-wide and customer-specific connections. | 119.4 | partial v3.17.NEXT | discovery shows MSP-wide versus customer connections; semantics per family unchanged |
| 3.40 |  | Support automatic synchronization, manual refresh, incremental updates and scheduled synchronization. | 119.4 | partial v3.17.NEXT | intelligence sources: scheduled, incremental (checkpoint), backoff; per-connection schedules 119.5 / 119.21 |
| 3.41 | Include a standardized interface for | Connection validation | 119.4 | done v3.17.NEXT | `FeedConnector.test_connection` (bounded dry run, POST, rate-limited, audited) |
| 3.42 | Include a standardized interface for | Supported capabilities | 119.4 | done v3.17.NEXT | `supplies` / `capabilities` on connectors, `Adapter.capabilities` |
| 3.43 | Include a standardized interface for | Customer mapping | 119.4 | partial v3.17.NEXT | customer mapping interface is the 119.5 inventory writer |
| 3.44 | Include a standardized interface for | Asset mapping | 119.4 | partial v3.17.NEXT | asset mapping interface is the 119.5 inventory writer |
| 3.45 | Include a standardized interface for | Data retrieval | 119.4 | done v3.17.NEXT | `threat_exposure.http` over `core.safe_http.download_to_file` |
| 3.46 | Include a standardized interface for | Normalization | 119.4 | done v3.17.NEXT | `FeedConnector.normalize` (bad record counts as failed, never stops the run) |
| 3.47 | Include a standardized interface for | Error handling | 119.4 | done v3.17.NEXT | typed errors, redacted messages, `events.source_health` reasons |
| 3.48 | Include a standardized interface for | Synchronization health | 119.4 | partial v3.17.NEXT | sources: health from stored fields; per-connection inventory health 119.5 |
| 3.49 | Include a standardized interface for | Evidence collection | 119.4 | partial v3.17.NEXT | control evidence via 118.24 adapters; technology evidence 119.5 |
| 3.50 | Include a standardized interface for | Rate limiting | 119.4 | done v3.17.NEXT | per-host token bucket; 429 Retry-After sets `rate_limited_until` |
| 3.51 | Include a standardized interface for | Pagination | 119.4 | done v3.17.NEXT | `FeedConnector.fetch` cursor pages up to `max_pages`; checkpoint advanced per complete page |
| 3.52 | Include a standardized interface for | Retry handling | 119.4 | done v3.17.NEXT | bounded retries with exponential backoff (5xx); failure backoff per source |
| 3.53 | Include a standardized interface for | Connection status | 119.4 | done v3.17.NEXT | `sources/health.py` states (disabled, never, current, stale, failing, rate limited, no fetcher) |
| 3.54 |  | All integrations must be read-only by default for this module. | 119.4 | done v3.17.NEXT | connectors issue GET only (`read_only`); adapters read stored rows |
| 3.55 |  | Do not perform configuration changes, install software, execute endpoint commands or modify third-party systems as part of intelligence collection. | 119.4 | done v3.17.NEXT | no write path exists in the client or the connectors |

## 4. Data Sources And Product Coverage

| # | Group | Requirement | Id | Status | Note |
|---|---|---|---|---|---|
| 4.01 |  | Audit every existing integration in clientst0r and consume all relevant data that is actually available. | 119.5 | partial v3.17.NEXT | RMM, MDM, network controller and configuration backup data consumed; security / backup enrichment 119.24 |
| 4.02 |  | Implement support through native adapters, existing integrations, documented APIs, standardized imports or generic connectors. | 119.5 | partial v3.17.NEXT | existing integrations via stored data; imports and generic connectors 119.20 / 119.21 |
| 4.03 | Rmm Platforms | NinjaOne | 119.5 | partial v3.17.NEXT | stored devices, OS, hardware and software consumed (rmm writer); patch and protection facts 119.24; fixture-tested (test_ti_inventory), not live tested |
| 4.04 | Rmm Platforms | Datto RMM | 119.5 | partial v3.17.NEXT | stored devices, OS, hardware and software consumed (rmm writer); patch and protection facts 119.24; fixture-tested (test_ti_inventory), not live tested |
| 4.05 | Rmm Platforms | ConnectWise Automate | 119.5 | partial v3.17.NEXT | stored devices, OS, hardware and software consumed (rmm writer); patch and protection facts 119.24; fixture-tested (test_ti_inventory), not live tested |
| 4.06 | Rmm Platforms | ConnectWise RMM | 119.20 | planned | no client; generic import / REST connector; native adapter only after API verification |
| 4.07 | Rmm Platforms | Atera | 119.5 | partial v3.17.NEXT | stored devices, OS, hardware and software consumed (rmm writer); patch and protection facts 119.24; fixture-tested (test_ti_inventory), not live tested |
| 4.08 | Rmm Platforms | Syncro | 119.24 | planned | PSA client exists; RMM assets API not verified |
| 4.09 | Rmm Platforms | N-able N-central | 119.20 | planned | no client; generic import / REST connector; native adapter only after API verification |
| 4.10 | Rmm Platforms | N-able N-sight | 119.20 | planned | no client; generic import / REST connector; native adapter only after API verification |
| 4.11 | Rmm Platforms | Tactical RMM | 119.5 | partial v3.17.NEXT | stored devices, OS, hardware and software consumed (rmm writer); patch and protection facts 119.24; fixture-tested (test_ti_inventory), not live tested |
| 4.12 | Rmm Platforms | Kaseya VSA | 119.20 | planned | no client; generic import / REST connector; native adapter only after API verification |
| 4.13 | Rmm Platforms | Pulseway | 119.20 | planned | no client; generic import / REST connector; native adapter only after API verification |
| 4.14 | Rmm Platforms | Action1 | 119.20 | planned | no client; generic import / REST connector; native adapter only after API verification |
| 4.15 | Rmm Platforms | ManageEngine Endpoint Central | 119.20 | planned | no client; generic import / REST connector; native adapter only after API verification |
| 4.16 | Rmm Platforms | Level.io | 119.20 | planned | no client; generic import / REST connector; native adapter only after API verification |
| 4.17 | Rmm Platforms | rem0te | 119.5 | partial v3.17.NEXT | stored computers and OS consumed (rmm writer); software inventory contract-gated (119.26); fixture-tested (test_ti_inventory), not live tested |
| 4.18 | Rmm Platforms | Other RMM platforms | 119.20 | planned | generic connector (119.20 / 119.21) |
| 4.01 |  | Audit every existing integration in clientst0r and consume all relevant data that is actually available. | 119.5 | planned |  |
| 4.02 |  | Implement support through native adapters, existing integrations, documented APIs, standardized imports or generic connectors. | 119.5 | planned |  |
| 4.03 | Rmm Platforms | NinjaOne | 119.5 | planned | existing API client; consume stored data (PROVIDERS.md); fixture tested only |
| 4.04 | Rmm Platforms | Datto RMM | 119.5 | planned | existing API client; consume stored data (PROVIDERS.md); fixture tested only |
| 4.05 | Rmm Platforms | ConnectWise Automate | 119.5 | planned | existing API client; consume stored data (PROVIDERS.md); fixture tested only |
| 4.06 | Rmm Platforms | ConnectWise RMM | 119.20 | partial v3.17.NEXT | generic file import (119.20) available; no client; generic import / REST connector; native adapter only after API verification |
| 4.07 | Rmm Platforms | Atera | 119.5 | planned | existing API client; consume stored data (PROVIDERS.md); fixture tested only |
| 4.08 | Rmm Platforms | Syncro | 119.24 | planned | PSA client exists; RMM assets API not verified |
| 4.09 | Rmm Platforms | N-able N-central | 119.20 | partial v3.17.NEXT | generic file import (119.20) available; no client; generic import / REST connector; native adapter only after API verification |
| 4.10 | Rmm Platforms | N-able N-sight | 119.20 | partial v3.17.NEXT | generic file import (119.20) available; no client; generic import / REST connector; native adapter only after API verification |
| 4.11 | Rmm Platforms | Tactical RMM | 119.5 | planned | existing API client; consume stored data (PROVIDERS.md); fixture tested only |
| 4.12 | Rmm Platforms | Kaseya VSA | 119.20 | partial v3.17.NEXT | generic file import (119.20) available; no client; generic import / REST connector; native adapter only after API verification |
| 4.13 | Rmm Platforms | Pulseway | 119.20 | partial v3.17.NEXT | generic file import (119.20) available; no client; generic import / REST connector; native adapter only after API verification |
| 4.14 | Rmm Platforms | Action1 | 119.20 | partial v3.17.NEXT | generic file import (119.20) available; no client; generic import / REST connector; native adapter only after API verification |
| 4.15 | Rmm Platforms | ManageEngine Endpoint Central | 119.20 | partial v3.17.NEXT | generic file import (119.20) available; no client; generic import / REST connector; native adapter only after API verification |
| 4.16 | Rmm Platforms | Level.io | 119.20 | partial v3.17.NEXT | generic file import (119.20) available; no client; generic import / REST connector; native adapter only after API verification |
| 4.17 | Rmm Platforms | rem0te | 119.5 | planned | existing RMM client (inventory, alerts); security findings contract-gated (119.26) |
| 4.18 | Rmm Platforms | Other RMM platforms | 119.20 | partial v3.17.NEXT | generic file import (119.20) available; generic connector (119.20 / 119.21) |
| 4.19 | Firewalls And Network Management | Fortinet FortiGate and FortiManager | 119.25 | planned | FortiGate SSH collector exists (firmware); FortiManager no code, API not verified |
| 4.20 | Firewalls And Network Management | SonicWall and NSM | 119.25 | planned | webhook choice only; firmware/API not verified |
| 4.21 | Firewalls And Network Management | Sophos Firewall and Sophos Central | 119.25 | planned | webhook choice only; firmware/API not verified |
| 4.22 | Firewalls And Network Management | Palo Alto and Panorama | 119.25 | planned | webhook choice only; firmware/API not verified |
| 4.23 | Firewalls And Network Management | WatchGuard | 119.25 | planned | no client; API not verified; generic connector meanwhile |
| 4.24 | Firewalls And Network Management | Cisco Meraki | 119.25 | planned | webhook choice only; firmware/API not verified |
| 4.25 | Firewalls And Network Management | Cisco security platforms | 119.25 | planned | netconfig IOS / ASA SSH collectors exist (firmware) |
| 4.26 | Firewalls And Network Management | Check Point | 119.25 | planned | no client; API not verified; generic connector meanwhile |
| 4.27 | Firewalls And Network Management | Ubiquiti UniFi | 119.5 | partial v3.17.NEXT | models and firmware of imported UniFi devices (network_controllers writer); fixture-tested (test_ti_inventory), not live tested |
| 4.28 | Firewalls And Network Management | TP-Link Omada | 119.5 | partial v3.17.NEXT | models and firmware of imported Omada devices (network_controllers writer); Omada client still has no client tests |
| 4.29 | Firewalls And Network Management | MikroTik | 119.25 | planned | netconfig SSH collector exists |
| 4.30 | Firewalls And Network Management | pfSense | 119.25 | planned | webhook choice only; firmware/API not verified |
| 4.31 | Firewalls And Network Management | OPNsense | 119.25 | planned | no client; API not verified; generic connector meanwhile |
| 4.32 | Firewalls And Network Management | OPNMGR | 119.26 | planned | no code; Agit8or Connect capability not in catalog; contract-gated |
| 4.33 | Firewalls And Network Management | Other firewall and network management platforms | 119.20 | partial v3.17.NEXT | generic file import (119.20) available; netconfig generic SSH + generic connector |
| 4.34 | Endpoint Security | SentinelOne | 119.24 | planned | generic webhook + RMM software match today; native API not verified |
| 4.35 | Endpoint Security | Microsoft Defender | 119.24 | planned | alerts via M365 Graph sync; security_alerts adapter is a stub |
| 4.36 | Endpoint Security | CrowdStrike | 119.24 | planned | generic webhook + RMM software match today; native API not verified |
| 4.37 | Endpoint Security | Huntress | 119.24 | planned | generic webhook + RMM software match today; native API not verified |
| 4.38 | Endpoint Security | ThreatLocker | 119.24 | planned | generic webhook + RMM software match today; native API not verified |
| 4.39 | Endpoint Security | Sophos | 119.24 | planned | generic webhook + RMM software match today; native API not verified |
| 4.40 | Endpoint Security | Bitdefender | 119.24 | planned | generic webhook + RMM software match today; native API not verified |
| 4.41 | Endpoint Security | ESET | 119.24 | planned | generic webhook + RMM software match today; native API not verified |
| 4.42 | Endpoint Security | Malwarebytes | 119.24 | planned | generic webhook + RMM software match today; native API not verified |
| 4.43 | Endpoint Security | Webroot | 119.24 | planned | generic webhook + RMM software match today; native API not verified |
| 4.44 | Endpoint Security | Other EDR, MDR, XDR and antivirus platforms | 119.21 | partial v3.17.NEXT | generic REST / signed webhook connectors into the inventory (protection kind); no vendor-specific mapping |
| 4.45 | Identity, Cloud And Device Management | Microsoft 365 | 119.24 | planned | existing Graph client; full sync manual only (AUDIT G4) |
| 4.46 | Identity, Cloud And Device Management | Microsoft Entra | 119.24 | planned | existing (CA policies, device compliance) |
| 4.47 | Identity, Cloud And Device Management | Microsoft Intune | 119.5 | partial v3.17.NEXT | Intune devices, OS and hardware (mdm writer); detected apps not fetched (119.24); fixture-tested (test_ti_inventory), not live tested |
| 4.48 | Identity, Cloud And Device Management | Microsoft Defender for Cloud | 119.24 | planned | no code; API / licensing not verified |
| 4.49 | Identity, Cloud And Device Management | Google Workspace | 119.24 | planned | licences only today; security data API not verified |
| 4.50 | Identity, Cloud And Device Management | Okta | 119.20 | planned | no code; generic connector; API not verified |
| 4.51 | Identity, Cloud And Device Management | Duo | 119.20 | planned | no code; generic connector; API not verified |
| 4.52 | Identity, Cloud And Device Management | JumpCloud | 119.20 | planned | no code; generic connector; API not verified |
| 4.53 | Identity, Cloud And Device Management | Other identity and MDM providers | 119.5 | partial v3.17.NEXT | Jamf, Kandji, Android Enterprise devices and apps as stored (mdm writer); fixture-tested (test_ti_inventory), not live tested |
| 4.50 | Identity, Cloud And Device Management | Okta | 119.20 | partial v3.17.NEXT | generic file import (119.20) available; no code; generic connector; API not verified |
| 4.51 | Identity, Cloud And Device Management | Duo | 119.20 | partial v3.17.NEXT | generic file import (119.20) available; no code; generic connector; API not verified |
| 4.52 | Identity, Cloud And Device Management | JumpCloud | 119.20 | partial v3.17.NEXT | generic file import (119.20) available; no code; generic connector; API not verified |
| 4.53 | Identity, Cloud And Device Management | Other identity and MDM providers | 119.5 | planned | Jamf, Kandji, ABM, Android Enterprise clients exist |
| 4.54 | Backup And Disaster Recovery | Veeam | 119.24 | planned | existing backup client; product version observation |
| 4.55 | Backup And Disaster Recovery | Datto | 119.20 | partial v3.17.NEXT | generic file import (119.20) available; no code; generic connector; API not verified |
| 4.56 | Backup And Disaster Recovery | Acronis | 119.20 | partial v3.17.NEXT | generic file import (119.20) available; no code; generic connector; API not verified |
| 4.57 | Backup And Disaster Recovery | Cove | 119.20 | partial v3.17.NEXT | generic file import (119.20) available; no code; generic connector; API not verified |
| 4.58 | Backup And Disaster Recovery | Dropsuite | 119.20 | partial v3.17.NEXT | generic file import (119.20) available; no code; generic connector; API not verified |
| 4.59 | Backup And Disaster Recovery | Synology | 119.20 | partial v3.17.NEXT | generic file import (119.20) available; hardware catalog only; generic connector |
| 4.60 | Backup And Disaster Recovery | Other backup providers | 119.24 | planned | PBS, Comet, restic/Borg/Kopia push exist |
| 4.61 | Email, Dns And Web Security | Check Point | 119.25 | planned | no client; API not verified; generic connector meanwhile |
| 4.62 | Email, Dns And Web Security | Microsoft Defender for Office 365 | 119.24 | planned | alerts via M365 Graph only |
| 4.63 | Email, Dns And Web Security | Proofpoint | 119.20 | partial v3.17.NEXT | generic file import (119.20) available; no code; generic connector; API not verified |
| 4.64 | Email, Dns And Web Security | Mimecast | 119.20 | partial v3.17.NEXT | generic file import (119.20) available; no code; generic connector; API not verified |
| 4.65 | Email, Dns And Web Security | Barracuda | 119.20 | partial v3.17.NEXT | generic file import (119.20) available; no code; generic connector; API not verified |
| 4.66 | Email, Dns And Web Security | Cloudflare | 119.20 | partial v3.17.NEXT | generic file import (119.20) available; no code; generic connector; API not verified |
| 4.67 | Email, Dns And Web Security | Cisco Umbrella | 119.20 | partial v3.17.NEXT | generic file import (119.20) available; no code; generic connector; API not verified |
| 4.68 | Email, Dns And Web Security | DNSFilter | 119.20 | partial v3.17.NEXT | generic file import (119.20) available; no code; generic connector; API not verified |
| 4.69 | Email, Dns And Web Security | dope.security | 119.20 | partial v3.17.NEXT | generic file import (119.20) available; no code; generic connector; API not verified |
| 4.70 | Email, Dns And Web Security | Other SWG, DNS, email and DLP providers | 119.20 | partial v3.17.NEXT | generic file import (119.20) available; generic connector + Customer 360 documented profile |
| 4.71 | Vulnerability And Security Management | Tenable | 119.23 | partial v3.17.NEXT | export file import (Nessus v2 (.nessus) and Nessus / Tenable CSV), fixture tested with synthetic files (`test_ti_ingest::ScannerParserTests` / `ScannerImportTests`); native API blocked on vendor credentials |
| 4.72 | Vulnerability And Security Management | Qualys | 119.23 | partial v3.17.NEXT | export file import (Qualys scan report CSV template), fixture tested with synthetic files (`test_ti_ingest::ScannerParserTests` / `ScannerImportTests`); native API blocked on vendor credentials |
| 4.73 | Vulnerability And Security Management | Rapid7 | 119.23 | partial v3.17.NEXT | export file import (Rapid7 CSV export template), fixture tested with synthetic files (`test_ti_ingest::ScannerParserTests` / `ScannerImportTests`); native API blocked on vendor credentials |
| 4.74 | Vulnerability And Security Management | Greenbone | 119.23 | partial v3.17.NEXT | export file import (Greenbone / OpenVAS XML report), fixture tested with synthetic files (`test_ti_ingest::ScannerParserTests` / `ScannerImportTests`); native API blocked on vendor credentials |
| 4.75 | Vulnerability And Security Management | Microsoft Defender Vulnerability Management | 119.24 | planned | no code; API / licensing not verified |
| 4.76 | Vulnerability And Security Management | Existing SIEM and SOC integrations | 119.21 | planned | SIEMWebhookEndpoint reused as generic ingestion |
| 4.77 | Vulnerability And Security Management | Existing security vendor webhook integrations | 119.21 | planned | SecurityVendorConnection webhook reused |
| 4.78 | Vulnerability And Security Management | Other authorized vulnerability assessment providers | 119.23 | done v3.17.NEXT | generic scanner import mapping: any CSV / XLSX / JSON / XML export mapped column by column to the scanner finding fields |
| 4.79 | Infrastructure And Monitoring | VMware | 119.20 | partial v3.17.NEXT | generic file import (119.20) available; no code; generic connector; API not verified |
| 4.80 | Infrastructure And Monitoring | Proxmox | 119.20 | partial v3.17.NEXT | generic file import (119.20) available; no code; generic connector; API not verified |
| 4.81 | Infrastructure And Monitoring | Hyper-V | 119.20 | partial v3.17.NEXT | generic file import (119.20) available; no code; generic connector; API not verified |
| 4.82 | Infrastructure And Monitoring | Synology | 119.20 | partial v3.17.NEXT | generic file import (119.20) available; hardware catalog only; generic connector |
| 4.83 | Infrastructure And Monitoring | QNAP | 119.20 | partial v3.17.NEXT | generic file import (119.20) available; no code; generic connector; API not verified |
| 4.84 | Infrastructure And Monitoring | Zabbix | 119.20 | partial v3.17.NEXT | generic file import (119.20) available; no code; generic connector; API not verified |
| 4.85 | Infrastructure And Monitoring | PRTG | 119.20 | partial v3.17.NEXT | generic file import (119.20) available; no code; generic connector; API not verified |
| 4.86 | Infrastructure And Monitoring | m0nitor | 119.26 | planned | no code; planned Connect app; contract-gated |
| 4.87 | Infrastructure And Monitoring | Other monitoring and infrastructure platforms | 119.20 | planned | generic connector |
| 4.88 |  | These lists are coverage targets, not an exhaustive list or an assumption that every vendor offers an accessible API. | 119.5 | done v3.17.NEXT | PROVIDERS.md lists coverage targets with honest statuses |
| 4.87 | Infrastructure And Monitoring | Other monitoring and infrastructure platforms | 119.20 | partial v3.17.NEXT | generic file import (119.20) available; generic connector |
| 4.88 |  | These lists are coverage targets, not an exhaustive list or an assumption that every vendor offers an accessible API. | 119.5 | planned |  |
| 4.89 |  | Verify actual API support, authentication requirements, licensing dependencies and permissions using current official vendor documentation. | 119.5 | planned |  |
| 4.90 |  | Implement existing and accessible integrations first. | 119.5 | done v3.17.NEXT | writers consume the existing stored integration data first |
| 4.91 |  | Do not fabricate API endpoints, credentials, successful connections, observations or integration support. | 119.5 | done v3.17.NEXT | writers read only rows the existing syncs store; nothing claimed live tested |
| 4.92 | Maintain a provider capability matrix identifying | Fully implemented | 119.4 | done v3.17.NEXT | `CapabilityDeclaration.status` / `fixture_tested` / live record (date, by, note; check constraint); page shows each |
| 4.93 | Maintain a provider capability matrix identifying | Partially implemented | 119.4 | done v3.17.NEXT | `CapabilityDeclaration.status` / `fixture_tested` / live record (date, by, note; check constraint); page shows each |
| 4.94 | Maintain a provider capability matrix identifying | Import supported | 119.4 | done v3.17.NEXT | `CapabilityDeclaration.status` / `fixture_tested` / live record (date, by, note; check constraint); page shows each |
| 4.95 | Maintain a provider capability matrix identifying | Generic connector supported | 119.4 | done v3.17.NEXT | `CapabilityDeclaration.status` / `fixture_tested` / live record (date, by, note; check constraint); page shows each |
| 4.96 | Maintain a provider capability matrix identifying | Fixture tested | 119.4 | done v3.17.NEXT | `CapabilityDeclaration.status` / `fixture_tested` / live record (date, by, note; check constraint); page shows each |
| 4.97 | Maintain a provider capability matrix identifying | Live tested | 119.4 | done v3.17.NEXT | `CapabilityDeclaration.status` / `fixture_tested` / live record (date, by, note; check constraint); page shows each |
| 4.98 | Maintain a provider capability matrix identifying | Requires additional licensing | 119.4 | done v3.17.NEXT | `CapabilityDeclaration.status` / `fixture_tested` / live record (date, by, note; check constraint); page shows each |
| 4.99 | Maintain a provider capability matrix identifying | Planned | 119.4 | done v3.17.NEXT | `CapabilityDeclaration.status` / `fixture_tested` / live record (date, by, note; check constraint); page shows each |
| 4.100 | Maintain a provider capability matrix identifying | Unsupported | 119.4 | done v3.17.NEXT | `CapabilityDeclaration.status` / `fixture_tested` / live record (date, by, note; check constraint); page shows each |
| 4.101 |  | Continue independent implementation when live vendor credentials are unavailable. | 119.5 | done v3.17.NEXT | fixture data only; no vendor credentials needed |

## 5. Generic Connector And Import Builder

| # | Group | Requirement | Id | Status | Note |
|---|---|---|---|---|---|
| 5.01 |  | This is a critical requirement. | 119.20 | done v3.17.NEXT | import builder pages, readers and mapping (`threat_exposure/connectors/`); commit via the 119.5 writer; framing: the builder is a release blocker for vendor independence |
| 5.02 |  | Administrators must have a way to integrate products that clientst0r does not have a native adapter for. | 119.20 | done v3.17.NEXT | any tool that exports CSV / XLSX / JSON / XML: `views_connectors.py` |
| 5.03 | Create a user-friendly generic integration builder supporting | Read-only REST APIs | 119.21 | planned |  |
| 5.04 | Create a user-friendly generic integration builder supporting | JSON imports | 119.20 | done v3.17.NEXT | `connectors/files._read_json` (records path, depth limit, flattening) |
| 5.05 | Create a user-friendly generic integration builder supporting | CSV imports | 119.20 | done v3.17.NEXT | `imports.services.tabular` with the 10 MB / 20 000-record cap (`connectors/files.py`) |
| 5.06 | Create a user-friendly generic integration builder supporting | XLSX imports | 119.20 | done v3.17.NEXT | .xlsx only, macros and external links refused, stored values only (`files.check_xlsx_archive`) |
| 5.07 | Create a user-friendly generic integration builder supporting | XML imports | 119.20 | done v3.17.NEXT | defusedxml, DTD / entities refused (`files._read_xml`) |
| 5.08 | Create a user-friendly generic integration builder supporting | Authenticated webhooks | 119.21 | planned |  |
| 5.09 | Create a user-friendly generic integration builder supporting | Existing SIEM ingestion | 119.21 | planned |  |
| 5.10 | Create a user-friendly generic integration builder supporting | Scheduled imports | 119.21 | planned |  |
| 5.11 | Create a user-friendly generic integration builder supporting | RSS and Atom feeds | 119.21 | planned |  |
| 5.12 | Create a user-friendly generic integration builder supporting | STIX/TAXII where supported | 119.8 | done v3.17.NEXT | feeds/taxii.py: read-only TAXII 2.1 client (collection objects with added_after and next cursor, or a static STIX bundle), credentials in headers, page / object caps, TLP AMBER / RED skipped (`test_ti_news::TaxiiTests`; fixture tests). CISA AIS needs an agreement (SOURCES.md) |
| 5.13 | Create a user-friendly generic integration builder supporting | Existing integration framework capabilities | 119.4 | partial v3.17.NEXT | connectors reuse the registry and the safe client; builder 119.20 / 119.21 |
| 5.14 |  | Support common authentication options using the existing secure credential storage architecture. | 119.21 | planned | vault/secret_fields EncryptedTextField / SealedTextField |
| 5.15 |  | Provide a visual field mapping wizard. | 119.20 | done v3.17.NEXT | `/threat-exposure/intel/imports/<run>/map/` (column, transforms, mapped sample, customers, assets) |
| 5.16 |  | Third-party field         clientst0r field ------------------------------------------------ customer_name             Customer device_hostname           Asset hostname manufacturer              Manufacturer product_model             Hardware model firmware                  Firmware version operating_system          Operating system build_number              OS build installed_apps            Software inventory patch_status              Patch status security_status           Endpoint protection | 119.20 | done v3.17.NEXT | built-in template `generic-device-inventory` (migration 0015_import_builder) and `test_ti_imports` fixture; the example mapping is a seeded mapping template and a test fixture |
| 5.17 | Provide | Connection test | 119.21 | planned | file imports have no connection; REST / webhook test in 119.21 |
| 5.18 | Provide | Sample data preview | 119.20 | done v3.17.NEXT | first records and the mapped sample on the mapping page; preview rows on the dry run |
| 5.19 | Provide | Automatic field mapping suggestions | 119.20 | done v3.17.NEXT | `mapping.suggest` (header aliases); confirmed by the administrator |
| 5.20 | Provide | Customer mapping | 119.20 | done v3.17.NEXT | explicit: one customer or value by value, never guessed, only the importer's customers |
| 5.21 | Provide | Asset mapping | 119.20 | done v3.17.NEXT | unique host name or serial match within the same customer only; ambiguity counted |
| 5.22 | Provide | Data transformation using safe predefined operations | 119.20 | done v3.17.NEXT | `connectors/transforms.OPS` (20 fixed operations, literal parameters) |
| 5.23 | Provide | Validation | 119.20 | done v3.17.NEXT | `mapping.validate` / `validate_customer_rules` / row validation in `evaluate` |
| 5.24 | Provide | Duplicate detection | 119.20 | done v3.17.NEXT | duplicate records in a file; the same file again needs confirmation |
| 5.25 | Provide | Dry run | 119.20 | done v3.17.NEXT | `mapping.evaluate` writes nothing; catalog match counts shown |
| 5.26 | Provide | Import results | 119.20 | done v3.17.NEXT | run page: counts, per customer, inventory writer summary |
| 5.27 | Provide | Error reporting | 119.20 | done v3.17.NEXT | `ImportRowError` rows, formula-safe audited CSV |
| 5.28 | Provide | Reusable mapping templates | 119.20 | done v3.17.NEXT | `MappingTemplate` save / reuse / delete; templates never hold customers |
| 5.29 | Provide | Scheduled synchronization | 119.21 | planned |  |
| 5.30 | Provide | Import history | 119.20 | done v3.17.NEXT | `ImportRun` history scoped by customer |
| 5.31 |  | Do not allow arbitrary executable code in field mappings. | 119.20 | done v3.17.NEXT | no expression language, no user regex: `transforms.validate_chain` |
| 5.32 |  | Protect generic connectors against SSRF, unsafe redirects, credential leakage, malicious files and untrusted content. | 119.21 | planned |  |
| 5.33 |  | Support explicitly authorized private management endpoints through the existing network access policies. | 119.21 | planned |  |
| 5.01 |  | This is a critical requirement. | 119.20 | planned | framing: the builder is a release blocker for vendor independence |
| 5.02 |  | Administrators must have a way to integrate products that clientst0r does not have a native adapter for. | 119.20 | planned |  |
| 5.03 | Create a user-friendly generic integration builder supporting | Read-only REST APIs | 119.21 | done v3.17.NEXT | connectors/rest.py: endpoint, auth, pagination, JSON path, schedule; pages under intel/connectors/rest/ |
| 5.04 | Create a user-friendly generic integration builder supporting | JSON imports | 119.20 | planned |  |
| 5.05 | Create a user-friendly generic integration builder supporting | CSV imports | 119.20 | planned |  |
| 5.06 | Create a user-friendly generic integration builder supporting | XLSX imports | 119.20 | planned |  |
| 5.07 | Create a user-friendly generic integration builder supporting | XML imports | 119.20 | planned |  |
| 5.08 | Create a user-friendly generic integration builder supporting | Authenticated webhooks | 119.21 | done v3.17.NEXT | connectors/webhook.py: hashed URL token, HMAC-SHA256 over timestamp and body, replay window, size cap, rate limit |
| 5.09 | Create a user-friendly generic integration builder supporting | Existing SIEM ingestion | 119.21 | planned | SIEMWebhookEndpoint / SecurityVendorConnection deliveries as connector sources not wired yet; the generic signed receiver (5.08) covers new senders |
| 5.10 | Create a user-friendly generic integration builder supporting | Scheduled imports | 119.21 | done v3.17.NEXT | REST connectors on a schedule (ti_connectors, backoff, run requests); file imports on a schedule follow with 119.20 |
| 5.11 | Create a user-friendly generic integration builder supporting | RSS and Atom feeds | 119.21 | planned | RSS / Atom parser is 119.8 (feeds/rss.py); a connector kind for it is not wired |
| 5.12 | Create a user-friendly generic integration builder supporting | STIX/TAXII where supported | 119.8 | planned | generic TAXII 2.1 client in feeds/taxii.py; CISA AIS needs an agreement (SOURCES.md) |
| 5.13 | Create a user-friendly generic integration builder supporting | Existing integration framework capabilities | 119.4 | partial v3.17.NEXT | connectors reuse the registry and the safe client; builder 119.20 / 119.21 |
| 5.14 |  | Support common authentication options using the existing secure credential storage architecture. | 119.21 | done v3.17.NEXT | none / API key header / bearer / basic in the encrypted credential field; write-only, headers only, never in a URL or log |
| 5.15 |  | Provide a visual field mapping wizard. | 119.20 | planned |  |
| 5.16 |  | Third-party field         clientst0r field ------------------------------------------------ customer_name             Customer device_hostname           Asset hostname manufacturer              Manufacturer product_model             Hardware model firmware                  Firmware version operating_system          Operating system build_number              OS build installed_apps            Software inventory patch_status              Patch status security_status           Endpoint protection | 119.20 | planned | the example mapping is a seeded mapping template and a test fixture |
| 5.17 | Provide | Connection test | 119.21 | done v3.17.NEXT | POST connection test: one bounded GET of the first page, nothing stored, 10/h per user, audited |
| 5.18 | Provide | Sample data preview | 119.20 | planned |  |
| 5.19 | Provide | Automatic field mapping suggestions | 119.20 | planned |  |
| 5.20 | Provide | Customer mapping | 119.20 | planned |  |
| 5.21 | Provide | Asset mapping | 119.20 | planned |  |
| 5.22 | Provide | Data transformation using safe predefined operations | 119.20 | planned |  |
| 5.23 | Provide | Validation | 119.20 | planned |  |
| 5.24 | Provide | Duplicate detection | 119.20 | planned |  |
| 5.25 | Provide | Dry run | 119.20 | planned |  |
| 5.26 | Provide | Import results | 119.20 | planned |  |
| 5.27 | Provide | Error reporting | 119.20 | planned |  |
| 5.28 | Provide | Reusable mapping templates | 119.20 | planned |  |
| 5.29 | Provide | Scheduled synchronization | 119.21 | done v3.17.NEXT | connectors/schedule.py |
| 5.30 | Provide | Import history | 119.20 | planned |  |
| 5.31 |  | Do not allow arbitrary executable code in field mappings. | 119.20 | planned |  |
| 5.32 |  | Protect generic connectors against SSRF, unsafe redirects, credential leakage, malicious files and untrusted content. | 119.21 | done v3.17.NEXT | 119.4 safe client per hop, every hop on the allowed host, credentials dropped across hosts and redacted, credential query parameters refused, JSON only, fixed path syntax, size and record caps |
| 5.33 |  | Support explicitly authorized private management endpoints through the existing network access policies. | 119.21 | done v3.17.NEXT | private endpoints only for hosts in IntelHostAllowance (RFC 1918 / CGNAT / ULA; never loopback, link-local or metadata); plain http only for such a host |
| 5.34 |  | Document a stable, versioned ingestion API and adapter SDK with working examples for third-party developers. | 119.22 | done v3.17.NEXT | `/api/threat-intel/v1/` (`threat_exposure/api_ingest.py`), adapter SDK `connectors/sdk.py`, docs/threat_intel/INGESTION_API.md with example payloads and client exercised by `test_ti_ingest::IngestApiTests` |

## 6. Customer 360 And Internal Data Collection

| # | Group | Requirement | Id | Status | Note |
|---|---|---|---|---|---|
| 6.01 |  | Automatically use all relevant existing clientst0r records. | 119.5 | partial v3.17.NEXT | technology facts from every listed record that carries a product or version; the rest are read by the Phase 118 assessment, not as inventory |
| 6.02 | Include | Customer 360 profiles | 119.5 | partial v3.17.NEXT | Customer 360 business applications and cloud services; profile fields are read by Phase 118 |
| 6.03 | Include | Customer industry | 119.5 | planned |  |
| 6.04 | Include | Business type | 119.5 | planned |  |
| 6.05 | Include | Customer size | 119.5 | planned |  |
| 6.06 | Include | Locations | 119.5 | planned |  |
| 6.07 | Include | Assets | 119.5 | done v3.17.NEXT | inventory writers: documented assets, RMM, MDM, network controllers, configuration backups; fixture-tested (test_ti_inventory), not live tested |
| 6.08 | Include | Hardware | 119.5 | done v3.17.NEXT | inventory writers: documented assets, RMM, MDM, network controllers, configuration backups; fixture-tested (test_ti_inventory), not live tested |
| 6.09 | Include | Software | 119.5 | done v3.17.NEXT | inventory writers: documented assets, RMM, MDM, network controllers, configuration backups; fixture-tested (test_ti_inventory), not live tested |
| 6.10 | Include | Flexible assets | 119.5 | planned |  |
| 6.11 | Include | Infrastructure | 119.5 | done v3.17.NEXT | inventory writers: documented assets, RMM, MDM, network controllers, configuration backups; fixture-tested (test_ti_inventory), not live tested |
| 6.12 | Include | Servers | 119.5 | done v3.17.NEXT | inventory writers: documented assets, RMM, MDM, network controllers, configuration backups; fixture-tested (test_ti_inventory), not live tested |
| 6.13 | Include | Workstations | 119.5 | done v3.17.NEXT | inventory writers: documented assets, RMM, MDM, network controllers, configuration backups; fixture-tested (test_ti_inventory), not live tested |
| 6.14 | Include | Operating systems | 119.5 | done v3.17.NEXT | inventory writers: documented assets, RMM, MDM, network controllers, configuration backups; fixture-tested (test_ti_inventory), not live tested |
| 6.15 | Include | Firmware | 119.5 | done v3.17.NEXT | inventory writers: documented assets, RMM, MDM, network controllers, configuration backups; fixture-tested (test_ti_inventory), not live tested |
| 6.16 | Include | Network equipment | 119.5 | done v3.17.NEXT | inventory writers: documented assets, RMM, MDM, network controllers, configuration backups; fixture-tested (test_ti_inventory), not live tested |
| 6.17 | Include | Firewalls | 119.5 | done v3.17.NEXT | inventory writers: documented assets, RMM, MDM, network controllers, configuration backups; fixture-tested (test_ti_inventory), not live tested |
| 6.18 | Include | VPNs | 119.5 | planned |  |
| 6.19 | Include | Domains | 119.5 | planned |  |
| 6.20 | Include | DNS information | 119.5 | planned |  |
| 6.21 | Include | Hosting providers | 119.5 | planned |  |
| 6.22 | Include | Website monitors | 119.5 | planned |  |
| 6.23 | Include | Certificates | 119.5 | planned |  |
| 6.24 | Include | External services | 119.5 | done v3.17.NEXT | external services writer (application, OS, exposure kept on the service); fixture-tested (test_ti_inventory), not live tested |
| 6.25 | Include | Internet-facing applications | 119.5 | done v3.17.NEXT | external services writer (application, OS, exposure kept on the service); fixture-tested (test_ti_inventory), not live tested |
| 6.26 | Include | Internal applications | 119.5 | done v3.17.NEXT | external services writer (application, OS, exposure kept on the service); fixture-tested (test_ti_inventory), not live tested |
| 6.27 | Include | Cloud services | 119.5 | done v3.17.NEXT | Customer 360 cloud services and business applications writers; fixture-tested (test_ti_inventory), not live tested |
| 6.28 | Include | Business applications | 119.5 | done v3.17.NEXT | Customer 360 cloud services and business applications writers; fixture-tested (test_ti_inventory), not live tested |
| 6.29 | Include | Vendors | 119.5 | planned |  |
| 6.30 | Include | Software licenses | 119.5 | planned |  |
| 6.31 | Include | Backup infrastructure | 119.5 | planned |  |
| 6.32 | Include | Hypervisors | 119.5 | partial v3.17.NEXT | hypervisors as documented assets / RMM devices with their OS; no hypervisor API |
| 6.33 | Include | Email systems | 119.5 | planned |  |
| 6.34 | Include | Phone systems | 119.5 | planned |  |
| 6.35 | Include | Security controls | 119.5 | planned |  |
| 6.36 | Include | Existing risk assessments | 119.5 | planned |  |
| 6.37 | Include | Security exceptions | 119.5 | planned |  |
| 6.38 | Include | Existing vulnerabilities | 119.5 | planned |  |
| 6.39 | Include | Existing security alerts | 119.5 | planned |  |
| 6.40 | Include | Incident history | 119.5 | planned |  |
| 6.41 | Include | Relevant remediation tickets | 119.5 | planned |  |
| 6.42 | Include | End-of-life information | 119.5 | partial v3.17.NEXT | catalog lifecycle shown on the product drill-down; asset EOL dates not read into the inventory |
| 6.43 | Include | Authorized integration observations | 119.5 | done v3.17.NEXT | every integration that stores devices / software / firmware; fixture-tested (test_ti_inventory), not live tested |
| 6.44 | Include | Documented network dependencies | 119.5 | planned |  |
| 6.45 |  | The feature must remain useful when no external integrations are configured. | 119.5 | done v3.17.NEXT | RunnerTests.test_customer_with_no_integrations_uses_documentation |
| 6.46 |  | Manual documentation must be a supported first-class source. | 119.5 | done v3.17.NEXT | documentation writers + technician-added facts (ManualTests) |
| 6.47 |  | Allow technicians to add missing information directly from a threat assessment or advisory screen. | 119.16 | planned |  |

## 7. Normalization And Evidence Management

| # | Group | Requirement | Id | Status | Note |
|---|---|---|---|---|---|
| 7.01 |  | Build a unified normalized technology inventory. | 119.5 | done v3.17.NEXT | InventoryObservation rows written by inventory/writer.apply |
| 7.02 |  | Different providers may describe the same product differently. | 119.3 | done v3.17.NEXT | catalog.resolver: identifiers, exact / normalized / token aliases, product names, manufacturer aliases (ResolverTests) |
| 7.03 |  | Windows Server 2016 Microsoft Windows Server 2016 Standard Windows Server 2016 Datacenter Microsoft Windows NT 10.0.14393 | 119.3 | done v3.17.NEXT | seed aliases; all four strings resolve to Windows Server 2016 with edition and build kept (ResolverTests.test_spec_example_strings_map_to_one_product_with_edition_and_build) |
| 7.04 |  | Normalize product identity while preserving editions, builds and version-specific differences. | 119.3 | done v3.17.NEXT | CatalogMatch keeps edition, reported version and the version parsed under the product scheme |
| 7.05 | Support | Manufacturer aliases | 119.3 | done v3.17.NEXT | ManufacturerAlias + corporate-suffix normalization; admin page; review mapping adds vendor aliases |
| 7.06 | Support | Product aliases | 119.3 | done v3.17.NEXT | ProductAlias exact / normalized / token (two words at least, no regex); one-word aliases limited to their manufacturer |
| 7.07 | Support | CPE identifiers | 119.3 | done v3.17.NEXT | CPE 2.3 and 2.2 canonicalized (version split off); seeded for common products |
| 7.08 | Support | Package URLs where applicable | 119.3 | done v3.17.NEXT | package URL canonicalized (type / namespace lower-case, no version / qualifiers) |
| 7.09 | Support | Product families | 119.3 | done v3.17.NEXT | Product.parent family chains; CatalogIndex.family_ids for 119.10 family matches |
| 7.10 | Support | Hardware models | 119.3 | partial v3.17.NEXT | products of kind hardware are supported and resolvable; no hardware models seeded and no link to hardware.EquipmentModel yet (119.5) |
| 7.11 | Support | Editions | 119.3 | done v3.17.NEXT | ProductEdition rows detected in the reported text (longest first) |
| 7.12 | Support | Version ranges | 119.3 | done v3.17.NEXT | catalog.versions ranges: 118.25 syntax, lists, hyphen and wildcard ranges, structured / OSV events (RangeTableTests, IntelParityTests) |
| 7.13 | Support | Build numbers | 119.3 | done v3.17.NEXT | Windows build scheme (major.minor.build.revision; a missing revision on the same build is unknown) |
| 7.14 | Support | Firmware versions | 119.3 | done v3.17.NEXT | firmware vendor schemes FortiOS, Cisco IOS / IOS XE, Junos, PAN-OS (CompareTableTests) |
| 7.15 | Support | Installed components | 119.3 | partial v3.17.NEXT | components are catalog products (kind package, purl); matching an advisory component to installed components is 119.10 |
| 7.16 | Support | Configuration prerequisites | 119.3 | partial v3.17.NEXT | stored on AdvisoryAffected (119.2); evaluating configuration prerequisites is 119.10 |
| 7.17 | Support | Vendor-specific version comparison | 119.3 | done v3.17.NEXT | per-product version scheme and vendor scheme; semver, dotted, PEP 440, rpm, Debian, Windows build, vendor (no new dependency) |
| 7.18 | Support | Patch supersedence | 119.3 | done v3.17.NEXT | PatchSupersedence edits and lifecycle.fix_installed (transitive, per product; LifecycleTests) |
| 7.19 | Support | Backported security fixes | 119.3 | done v3.17.NEXT | fixed-build lists override a range; backporting vendors without a fixed build give unknown (BackportTests) |
| 7.20 | Support | Product lifecycle | 119.3 | done v3.17.NEXT | lifecycle dates and state (unknown when no date); Microsoft dates seeded |
| 7.21 |  | Maintain an administrator-editable product mapping catalog. | 119.3 | done v3.17.NEXT | Technology catalog pages (threat_manage_catalog for every customer, audited edits; CatalogPageTests) |
| 7.22 |  | Provide a review queue for unidentified and ambiguous products. | 119.3 | done v3.17.NEXT | unmatched / ambiguous strings queue (catalog.review), map or ignore; fuzzy suggestions never confirm. Fed by 119.5 / 119.10 callers |
| 7.23 | Every observation must include | MSP tenant | 119.5 | done v3.17.NEXT | stored on every observation (customer, asset/service/device, source connection + record, reported and normalized value, observed / last sync, evidence reference, confidence, fresh until, verification); one MSP per install |
| 7.24 | Every observation must include | Customer | 119.5 | done v3.17.NEXT | stored on every observation (customer, asset/service/device, source connection + record, reported and normalized value, observed / last sync, evidence reference, confidence, fresh until, verification); one MSP per install |
| 7.25 | Every observation must include | Associated asset or service | 119.5 | done v3.17.NEXT | stored on every observation (customer, asset/service/device, source connection + record, reported and normalized value, observed / last sync, evidence reference, confidence, fresh until, verification); one MSP per install |
| 7.26 | Every observation must include | Source integration | 119.5 | done v3.17.NEXT | stored on every observation (customer, asset/service/device, source connection + record, reported and normalized value, observed / last sync, evidence reference, confidence, fresh until, verification); one MSP per install |
| 7.27 | Every observation must include | Source record identifier | 119.5 | done v3.17.NEXT | stored on every observation (customer, asset/service/device, source connection + record, reported and normalized value, observed / last sync, evidence reference, confidence, fresh until, verification); one MSP per install |
| 7.28 | Every observation must include | Original value where safe | 119.5 | done v3.17.NEXT | stored on every observation (customer, asset/service/device, source connection + record, reported and normalized value, observed / last sync, evidence reference, confidence, fresh until, verification); one MSP per install |
| 7.29 | Every observation must include | Normalized value | 119.5 | done v3.17.NEXT | stored on every observation (customer, asset/service/device, source connection + record, reported and normalized value, observed / last sync, evidence reference, confidence, fresh until, verification); one MSP per install |
| 7.30 | Every observation must include | Observation timestamp | 119.5 | done v3.17.NEXT | stored on every observation (customer, asset/service/device, source connection + record, reported and normalized value, observed / last sync, evidence reference, confidence, fresh until, verification); one MSP per install |
| 7.31 | Every observation must include | Last successful synchronization | 119.5 | done v3.17.NEXT | stored on every observation (customer, asset/service/device, source connection + record, reported and normalized value, observed / last sync, evidence reference, confidence, fresh until, verification); one MSP per install |
| 7.32 | Every observation must include | Evidence reference | 119.5 | done v3.17.NEXT | stored on every observation (customer, asset/service/device, source connection + record, reported and normalized value, observed / last sync, evidence reference, confidence, fresh until, verification); one MSP per install |
| 7.33 | Every observation must include | Confidence | 119.5 | done v3.17.NEXT | stored on every observation (customer, asset/service/device, source connection + record, reported and normalized value, observed / last sync, evidence reference, confidence, fresh until, verification); one MSP per install |
| 7.34 | Every observation must include | Freshness period | 119.5 | done v3.17.NEXT | stored on every observation (customer, asset/service/device, source connection + record, reported and normalized value, observed / last sync, evidence reference, confidence, fresh until, verification); one MSP per install |
| 7.35 | Every observation must include | Verification status | 119.5 | done v3.17.NEXT | stored on every observation (customer, asset/service/device, source connection + record, reported and normalized value, observed / last sync, evidence reference, confidence, fresh until, verification); one MSP per install |
| 7.36 |  | When multiple sources report the same asset, consolidate the asset without losing the individual source evidence. | 119.5 | done v3.17.NEXT | AssetIdentity + one link per source record; observations kept per source (IdentityTests, RunnerTests) |
| 7.37 |  | Do not merge assets across customers. | 119.5 | done v3.17.NEXT | consolidation per customer only (test_different_providers_across_customers_never_merge) |
| 7.38 |  | Do not identify assets solely by IP address or hostname. | 119.5 | done v3.17.NEXT | strong keys only: serial, UUID, MAC, device ids, integration links (IdentityTests) |
| 7.39 |  | Respect existing customer ownership and device mapping rules. | 119.5 | done v3.17.NEXT | only resolved RMM devices / mapped MDM devices are written; same-customer links only |
| 7.40 |  | Unresolved ownership must enter a review queue. | 119.5 | done v3.17.NEXT | OwnershipReview rows (ownership.sync); queue UI page is 119.16, list on the inventory overview |
| 7.41 |  | When sources disagree, display both observations, explain the conflict and create a verification task where appropriate. | 119.5 | done v3.17.NEXT | both rows kept, marked conflicting, explained in a VerificationTask (inventory_version_conflict) |
| 7.42 |  | A disconnected integration must never erase historical evidence or silently indicate a secure condition. | 119.5 | done v3.17.NEXT | held connections keep rows, marked stale (test_disconnected_source_keeps_history_and_reads_stale) |

## 8. Global Threat Intelligence And Newsfeeds

| # | Group | Requirement | Id | Status | Note |
|---|---|---|---|---|---|
| 8.01 |  | Implement an extensible threat intelligence source registry. | 119.6 | done v3.17.NEXT | fixture-tested; 119.4 registry plus fetchers registered by `feeds/registry.py`; custom sources pick a registered fetcher (`test_ti_core_feeds::FeedPageTests`) |
| 8.02 |  | Support all relevant publicly accessible and appropriately licensed sources, including additional administrator-defined sources. | 119.6 | done v3.17.NEXT | core free sources built (119.6); administrator-defined sources (mirrors read by a registered fetcher, created disabled) (`test_ti_core_feeds::FeedPageTests`); ecosystem / vendor / news sources are 119.7 / 119.8 |
| 8.03 |  | Prioritize free and open intelligence sources. | 119.6 | done v3.17.NEXT | every built-in core source is free and needs no account; the NVD key is optional |
| 8.04 | Core Vulnerability Sources | CISA Known Exploited Vulnerabilities | 119.6 | done v3.17.NEXT | fixture-tested (`test_ti_core_feeds::KevFeedTests`); not live tested |
| 8.05 | Core Vulnerability Sources | NIST National Vulnerability Database | 119.6 | done v3.17.NEXT | fixture-tested; NVD API 2.0 backfill + 120-day incremental windows, apiKey header, notice shown (`test_ti_core_feeds::NvdFeedTests`); not live tested |
| 8.06 | Core Vulnerability Sources | Official CVE List | 119.6 | done v3.17.NEXT | fixture-tested; CVE JSON 5 delta log queue, CNA container (`test_ti_core_feeds::CveListFeedTests`); no baseline archive import; not live tested |
| 8.07 | Core Vulnerability Sources | FIRST EPSS | 119.6 | done v3.17.NEXT | fixture-tested; daily bulk file, scores only CVEs with a threat (`test_ti_core_feeds::EpssFeedTests`); not live tested |
| 8.08 | Core Vulnerability Sources | CISA Vulnrichment | 119.6 | done v3.17.NEXT | fixture-tested; CISA ADP container (SSVC exploitation, KEV, CVSS) (`test_ti_core_feeds::VulnrichmentFeedTests`); SSVC automatable / technical impact not stored; not live tested |
| 8.09 | Core Vulnerability Sources | Microsoft Security Response Center | 119.7 | planned |  |
| 8.10 | Core Vulnerability Sources | CERT-EU | 119.7 | planned |  |
| 8.11 | Core Vulnerability Sources | CERT/CC | 119.7 | planned |  |
| 8.12 | Core Vulnerability Sources | OSV | 119.7 | planned |  |
| 8.13 | Core Vulnerability Sources | GitHub Security Advisories | 119.7 | planned |  |
| 8.14 | Core Vulnerability Sources | Vendor-issued security advisories | 119.7 | planned |  |
| 8.15 | Core Vulnerability Sources | CSAF and VEX documents where available | 119.7 | planned |  |
| 8.16 |  | Include available advisories for all supported hardware, software, security, cloud, RMM, firewall, backup and infrastructure vendors. | 119.7 | planned |  |
| 8.17 |  | Prioritize vendors represented in customer inventories. | 119.7 | planned |  |
| 8.01 |  | Implement an extensible threat intelligence source registry. | 119.6 | planned |  |
| 8.02 |  | Support all relevant publicly accessible and appropriately licensed sources, including additional administrator-defined sources. | 119.6 | planned |  |
| 8.03 |  | Prioritize free and open intelligence sources. | 119.6 | planned |  |
| 8.04 | Core Vulnerability Sources | CISA Known Exploited Vulnerabilities | 119.6 | planned |  |
| 8.05 | Core Vulnerability Sources | NIST National Vulnerability Database | 119.6 | planned |  |
| 8.06 | Core Vulnerability Sources | Official CVE List | 119.6 | planned |  |
| 8.07 | Core Vulnerability Sources | FIRST EPSS | 119.6 | planned |  |
| 8.08 | Core Vulnerability Sources | CISA Vulnrichment | 119.6 | planned |  |
| 8.09 | Core Vulnerability Sources | Microsoft Security Response Center | 119.7 | done v3.17.NEXT | feeds/msrc.py: MSRC CSAF advisories through the shared CSAF parser (KB vendor fixes, fixed builds, Exploited:Yes) and CVRF v3 update supersedence into PatchSupersedence (MsrcTests; fixture tests) |
| 8.10 | Core Vulnerability Sources | CERT-EU | 119.7 | done v3.17.NEXT | feeds/certeu.py: CERT-EU RSS as metadata-only advisories with CVE ids, defusedxml, ETag (CertTests; fixture tests) |
| 8.11 | Core Vulnerability Sources | CERT/CC | 119.7 | done v3.17.NEXT | feeds/certcc.py: monthly summaries, notes and vendor status (as text, never product ranges) (CertTests.test_certcc_notes; fixture tests) |
| 8.12 | Core Vulnerability Sources | OSV | 119.7 | done v3.17.NEXT | feeds/osv.py: per-ecosystem all.zip bootstrap under the 119.4 download caps, then modified_id.csv increments; Chainguard / Wolfi and MAL- excluded by default; no /query with package lists (OsvTests; fixture tests) |
| 8.13 | Core Vulnerability Sources | GitHub Security Advisories | 119.7 | done v3.17.NEXT | feeds/ghsa.py: REST advisories by updated time cursor, optional token, withdrawn kept (GhsaTests; fixture tests) |
| 8.14 | Core Vulnerability Sources | Vendor-issued security advisories | 119.7 | partial | Red Hat and Siemens CSAF, MSRC, FortiGuard PSIRT and CISA advisories RSS (metadata) built in; other vendors through a custom CSAF or advisory RSS source. Remaining: more built-in vendor PSIRT definitions, each verified first |
| 8.15 | Core Vulnerability Sources | CSAF and VEX documents where available | 119.7 | done v3.17.NEXT | feeds/csaf.py: provider-metadata discovery (directory changes.csv and ROLIE), product tree with relationships, VEX statuses (known not affected never listed), TLP AMBER/RED skipped, same-host documents only (CsafParseTests, CsafFetchTests). Not done: OpenPGP / sha256 checks |
| 8.16 |  | Include available advisories for all supported hardware, software, security, cloud, RMM, firewall, backup and infrastructure vendors. | 119.7 | partial | any CSAF provider or advisory RSS feed can be added as a custom source (fetcher csaf / advisory_rss). Remaining: built-in definitions for every supported vendor |
| 8.17 |  | Prioritize vendors represented in customer inventories. | 119.7 | planned | not built: CSAF document selection is by change time, not by vendors in customer inventories (needs 119.5 inventory) |
| 8.18 | Support appropriate feeds from | BleepingComputer | 119.8 | planned | metadata only |
| 8.19 | Support appropriate feeds from | The Hacker News | 119.8 | planned | metadata only |
| 8.20 | Support appropriate feeds from | SecurityWeek | 119.8 | planned | metadata only |
| 8.21 | Support appropriate feeds from | KrebsOnSecurity | 119.8 | planned | metadata only |
| 8.22 | Support appropriate feeds from | SANS Internet Storm Center | 119.8 | planned | metadata only |
| 8.23 | Support appropriate feeds from | Microsoft Threat Intelligence | 119.8 | planned | metadata only |
| 8.24 | Support appropriate feeds from | Google Threat Intelligence | 119.8 | planned | metadata only |
| 8.25 | Support appropriate feeds from | Cisco Talos | 119.8 | planned | metadata only |
| 8.26 | Support appropriate feeds from | Palo Alto Unit 42 | 119.8 | planned | metadata only |
| 8.27 | Support appropriate feeds from | FortiGuard Labs | 119.8 | planned | metadata only |
| 8.28 | Support appropriate feeds from | Sophos X-Ops | 119.8 | planned | metadata only |
| 8.29 | Support appropriate feeds from | SentinelLabs | 119.8 | planned | metadata only |
| 8.30 | Support appropriate feeds from | CrowdStrike | 119.8 | planned | metadata only |
| 8.31 | Support appropriate feeds from | Mandiant | 119.8 | planned | metadata only |
| 8.32 | Support appropriate feeds from | CERT organizations | 119.8 | planned | metadata only |
| 8.33 | Support appropriate feeds from | Other reputable security publications | 119.8 | planned | metadata only |
| 8.34 |  | Support custom feeds and optional authenticated intelligence providers. | 119.8 | planned | metadata only |
| 8.35 |  | Verify current source availability and usage terms. | 119.6 | partial | endpoints, formats and the NVD apiKey header re-checked 2026-12-13 from this host (SOURCES.md); some terms pages still unverified (marked there) |
| 8.36 |  | Respect licensing, attribution, rate limits and redistribution restrictions. | 119.6 | done v3.17.NEXT | attribution and licence per source on the source pages, NVD notice on the sources pages, NVD pacing to its documented limits, per-host token bucket, conditional requests; news metadata rule is 119.8 |
| 8.37 |  | For news sources, store permitted metadata, headlines, short summaries, publication dates and links to original articles rather than unnecessarily copying entire articles. | 119.8 | planned | metadata only |
| 8.38 |  | Support configurable source categories, trust levels, polling frequencies and source priority. | 119.6 | done v3.17.NEXT | category, trust level, priority and poll interval editable per source; a built-in refresh keeps them (`test_ti_core_feeds::FeedPageTests`) |
| 8.39 |  | Allow administrators to enable or disable individual feeds. | 119.6 | done v3.17.NEXT | enable / disable per source (119.4 page); every source starts disabled (`test_ti_core_feeds::FeedJobTests`) |
| 8.18 | Support appropriate feeds from | BleepingComputer | 119.8 | done v3.17.NEXT | built-in news source (disabled until enabled), metadata only; terms unverified (SOURCES.md); `test_ti_news::NewsStoreTests`, `RegistrationTests`; fixture tests, not live tested |
| 8.19 | Support appropriate feeds from | The Hacker News | 119.8 | done v3.17.NEXT | built-in news source (disabled until enabled), metadata only; terms unverified (SOURCES.md); `test_ti_news::NewsStoreTests`, `RegistrationTests`; fixture tests, not live tested |
| 8.20 | Support appropriate feeds from | SecurityWeek | 119.8 | done v3.17.NEXT | built-in news source (disabled until enabled), metadata only; terms unverified (SOURCES.md); `test_ti_news::NewsStoreTests`, `RegistrationTests`; fixture tests, not live tested |
| 8.21 | Support appropriate feeds from | KrebsOnSecurity | 119.8 | done v3.17.NEXT | built-in news source (disabled until enabled), metadata only; terms unverified (SOURCES.md); `test_ti_news::NewsStoreTests`, `RegistrationTests`; fixture tests, not live tested |
| 8.22 | Support appropriate feeds from | SANS Internet Storm Center | 119.8 | done v3.17.NEXT | not built in (owner decision 3: non-commercial terms, contact details in the User-Agent); an administrator adds it as a custom `news_rss` source under their own terms |
| 8.23 | Support appropriate feeds from | Microsoft Threat Intelligence | 119.8 | done v3.17.NEXT | built-in news source (disabled until enabled), metadata only; terms unverified (SOURCES.md); `test_ti_news::NewsStoreTests`, `RegistrationTests`; fixture tests, not live tested |
| 8.24 | Support appropriate feeds from | Google Threat Intelligence | 119.8 | done v3.17.NEXT | built-in news source (disabled until enabled), metadata only; terms unverified (SOURCES.md); `test_ti_news::NewsStoreTests`, `RegistrationTests`; fixture tests, not live tested |
| 8.25 | Support appropriate feeds from | Cisco Talos | 119.8 | done v3.17.NEXT | built-in news source (disabled until enabled), metadata only; terms unverified (SOURCES.md); `test_ti_news::NewsStoreTests`, `RegistrationTests`; fixture tests, not live tested |
| 8.26 | Support appropriate feeds from | Palo Alto Unit 42 | 119.8 | done v3.17.NEXT | built-in news source (disabled until enabled), metadata only; terms unverified (SOURCES.md); `test_ti_news::NewsStoreTests`, `RegistrationTests`; fixture tests, not live tested |
| 8.27 | Support appropriate feeds from | FortiGuard Labs | 119.8 | done v3.17.NEXT | built-in news source (disabled until enabled), metadata only; terms unverified (SOURCES.md); `test_ti_news::NewsStoreTests`, `RegistrationTests`; fixture tests, not live tested |
| 8.28 | Support appropriate feeds from | Sophos X-Ops | 119.8 | done v3.17.NEXT | built-in news source (disabled until enabled), metadata only; terms unverified (SOURCES.md); `test_ti_news::NewsStoreTests`, `RegistrationTests`; fixture tests, not live tested |
| 8.29 | Support appropriate feeds from | SentinelLabs | 119.8 | done v3.17.NEXT | built-in news source (disabled until enabled), metadata only; terms unverified (SOURCES.md); `test_ti_news::NewsStoreTests`, `RegistrationTests`; fixture tests, not live tested |
| 8.30 | Support appropriate feeds from | CrowdStrike | 119.8 | done v3.17.NEXT | built-in news source (disabled until enabled), metadata only; terms unverified (SOURCES.md); `test_ti_news::NewsStoreTests`, `RegistrationTests`; fixture tests, not live tested |
| 8.31 | Support appropriate feeds from | Mandiant | 119.8 | done v3.17.NEXT | through the Google Threat Intelligence feed (the Mandiant blog moved there); metadata only; `test_ti_news::NewsStoreTests`, `RegistrationTests`; fixture tests, not live tested |
| 8.32 | Support appropriate feeds from | CERT organizations | 119.8 | done v3.17.NEXT | CERT-EU, CERT/CC and CISA advisories are 119.7 advisory fetchers; any CERT news feed can be a custom `news_rss` source; `test_ti_news::NewsStoreTests`, `RegistrationTests`; fixture tests, not live tested |
| 8.33 | Support appropriate feeds from | Other reputable security publications | 119.8 | done v3.17.NEXT | any RSS / Atom feed as a custom source (`checkpoint.fetcher = news_rss`), metadata only; `test_ti_news::NewsStoreTests`, `RegistrationTests`; fixture tests, not live tested |
| 8.34 |  | Support custom feeds and optional authenticated intelligence providers. | 119.8 | partial v3.17.NEXT | fetchers for custom news feeds (`news_rss`) and authenticated TAXII collections (`taxii`, basic / bearer / API key credential, encrypted) exist (`test_ti_news::TaxiiTests`, `RegistrationTests`). Remaining: the form to add a custom source is the 119.6 registry page |
| 8.35 |  | Verify current source availability and usage terms. | 119.6 | planned |  |
| 8.36 |  | Respect licensing, attribution, rate limits and redistribution restrictions. | 119.6 | planned |  |
| 8.37 |  | For news sources, store permitted metadata, headlines, short summaries, publication dates and links to original articles rather than unnecessarily copying entire articles. | 119.8 | done v3.17.NEXT | NewsItem keeps headline, the feed excerpt as sanitized text (at most 500 characters; content:encoded / Atom content never read), dates, link without tracking parameters, categories (`test_ti_news::NewsParseTests`, `NewsStoreTests`); duplicate stories share a cluster key and never add risk twice |
| 8.38 |  | Support configurable source categories, trust levels, polling frequencies and source priority. | 119.6 | planned |  |
| 8.39 |  | Allow administrators to enable or disable individual feeds. | 119.6 | planned |  |
| 8.40 |  | Automatically deduplicate stories and advisories covering the same vulnerability or threat while preserving all supporting sources. | 119.9 | done v3.17.NEXT | fixture-tested; advisories of several sources for one CVE share one threat, no-CVE ones join by alias or merge on CVE assignment; every source row kept (`test_ti_advisory_processing::CveAssignmentTests`, `MultiCveTests`); story clustering is 119.8 |
| 8.41 |  | Do not require a paid subscription for the core functionality. | 119.6 | done v3.17.NEXT | no core feed needs a paid subscription |

## 9. Intelligence Processing

| # | Group | Requirement | Id | Status | Note |
|---|---|---|---|---|---|
| 9.01 | For every applicable advisory, collect and normalize | CVE identifier | 119.9 | done v3.17.NEXT | fixture-tested; `Advisory.cve_ids`, one threat per CVE |
| 9.02 | For every applicable advisory, collect and normalize | Other advisory identifiers | 119.9 | done v3.17.NEXT | fixture-tested; `Advisory.aliases`, `Threat.aliases` |
| 9.03 | For every applicable advisory, collect and normalize | Title | 119.9 | done v3.17.NEXT | fixture-tested |
| 9.04 | For every applicable advisory, collect and normalize | Description | 119.9 | done v3.17.NEXT | fixture-tested |
| 9.05 | For every applicable advisory, collect and normalize | Affected manufacturer | 119.9 | done v3.17.NEXT | fixture-tested; per affected product (`AdvisoryAffected.vendor_text`) |
| 9.06 | For every applicable advisory, collect and normalize | Affected products | 119.9 | done v3.17.NEXT | fixture-tested; one advisory, many products (`AdvisoryAffected`) |
| 9.07 | For every applicable advisory, collect and normalize | Affected versions | 119.9 | done v3.17.NEXT | fixture-tested; structured ranges per product; revised ranges are material revisions |
| 9.08 | For every applicable advisory, collect and normalize | Affected components | 119.9 | done v3.17.NEXT | fixture-tested; `AdvisoryAffected.affected_components` |
| 9.09 | For every applicable advisory, collect and normalize | Affected configurations | 119.9 | done v3.17.NEXT | fixture-tested; `AdvisoryAffected.configuration_prerequisites` |
| 9.10 | For every applicable advisory, collect and normalize | CVSS score and version | 119.9 | done v3.17.NEXT | fixture-tested; per source; NVD by default on the threat, others alongside |
| 9.11 | For every applicable advisory, collect and normalize | EPSS probability and percentile | 119.9 | done v3.17.NEXT | fixture-tested; source facts; the scoring source on the threat |
| 9.12 | For every applicable advisory, collect and normalize | Known exploitation status | 119.9 | done v3.17.NEXT | fixture-tested; strongest status any source states |
| 9.13 | For every applicable advisory, collect and normalize | Known ransomware association | 119.9 | done v3.17.NEXT | fixture-tested; KEV ransomware use |
| 9.14 | For every applicable advisory, collect and normalize | Severity | 119.9 | done v3.17.NEXT | fixture-tested; stated, else the CVSS band; unknown stays empty |
| 9.15 | For every applicable advisory, collect and normalize | Publication date | 119.9 | done v3.17.NEXT | fixture-tested |
| 9.16 | For every applicable advisory, collect and normalize | Last revision | 119.9 | done v3.17.NEXT | fixture-tested; `Advisory.revision`, `modified_at`, `last_seen_at` |
| 9.17 | For every applicable advisory, collect and normalize | Exploitation disclosure date | 119.9 | done v3.17.NEXT | fixture-tested; `exploitation_at` (earliest) |
| 9.18 | For every applicable advisory, collect and normalize | Patch availability | 119.9 | done v3.17.NEXT | fixture-tested; vendor first; provenance recorded |
| 9.19 | For every applicable advisory, collect and normalize | Fixed versions | 119.9 | done v3.17.NEXT | fixture-tested; per product and on the material state |
| 9.20 | For every applicable advisory, collect and normalize | Applicable security updates | 119.9 | done v3.17.NEXT | fixture-tested; `AdvisoryAffected.security_updates` (KB ids from the record or its remediation text), read by the correlator with catalog supersedence (`test_ti_engine::CatalogAndAdvisoryTests`, `CorrelationTests`) |
| 9.21 | For every applicable advisory, collect and normalize | Vendor-recommended mitigations | 119.9 | done v3.17.NEXT | fixture-tested; `Advisory.mitigations` list per source, shown as context, never as remediation |
| 9.22 | For every applicable advisory, collect and normalize | Vendor references | 119.9 | done v3.17.NEXT | fixture-tested; references per source row |
| 9.23 | For every applicable advisory, collect and normalize | Source references | 119.9 | done v3.17.NEXT | fixture-tested; references and `raw_ref` (URL of the source record only) |
| 9.24 | For every applicable advisory, collect and normalize | Source confidence | 119.9 | done v3.17.NEXT | fixture-tested; `IntelSource.trust_level` / `priority` drive precedence; provenance names the source |
| 9.25 | For every applicable advisory, collect and normalize | Advisory revision history | 119.9 | done v3.17.NEXT | fixture-tested; `AdvisoryRevision` field-level diffs (`RevisionTests`) |
| 9.26 |  | Support multiple advisories referring to the same CVE. | 119.9 | done v3.17.NEXT | fixture-tested; `MultiCveTests`, `PrecedenceTests` |
| 9.27 |  | Support one advisory describing multiple CVEs. | 119.9 | done v3.17.NEXT | fixture-tested; `Advisory.threats` links every CVE threat (`MultiCveTests`) |
| 9.28 |  | Process advisory updates, corrections, rejected CVEs, withdrawn advisories and revised affected version ranges. | 119.9 | done v3.17.NEXT | fixture-tested; `RevisionTests`, `RejectionTests`, `MultiCveTests::test_a_corrected_cve_list_moves_the_links` |
| 9.29 |  | Never assume an advisory is complete solely because one source has provided a record. | 119.9 | done v3.17.NEXT | fixture-tested; every source kept; effective values merged with provenance and alternatives |
| 9.30 |  | Maintain an auditable history of material changes. | 119.9 | done v3.17.NEXT | fixture-tested; `AdvisoryRevision` (material fields only, with source run) |

## 10. Automatic Customer Impact Correlation

| # | Group | Requirement | Id | Status | Note |
|---|---|---|---|---|---|
| 10.01 |  | This is the primary product feature. | 119.10 | done v3.17.NEXT | fixture-tested (`test_ti_engine::CorrelationTests`, `AcceptanceTests`) |
| 10.02 | Whenever a threat or vulnerability is received, determine | Which customers use the affected product? | 119.10 | done v3.17.NEXT | fixture-tested (`test_ti_engine::CorrelationTests`, `AcceptanceTests`) |
| 10.03 | Whenever a threat or vulnerability is received, determine | Which customers could use the affected product? | 119.10 | done v3.17.NEXT | fixture-tested (`test_ti_engine::CorrelationTests`, `AcceptanceTests`) |
| 10.04 | Whenever a threat or vulnerability is received, determine | Which assets and services are associated with it? | 119.10 | done v3.17.NEXT | fixture-tested (`test_ti_engine::CorrelationTests`, `AcceptanceTests`) |
| 10.05 | Whenever a threat or vulnerability is received, determine | Which versions are installed? | 119.10 | done v3.17.NEXT | fixture-tested (`test_ti_engine::CorrelationTests`, `AcceptanceTests`) |
| 10.06 | Whenever a threat or vulnerability is received, determine | Which relevant configurations are documented? | 119.10 | done v3.17.NEXT | fixture-tested (`test_ti_engine::CorrelationTests`, `AcceptanceTests`) |
| 10.07 | Whenever a threat or vulnerability is received, determine | Is the service externally accessible? | 119.10 | done v3.17.NEXT | fixture-tested (`test_ti_engine::CorrelationTests`, `AcceptanceTests`) |
| 10.08 | Whenever a threat or vulnerability is received, determine | Is access restricted? | 119.10 | done v3.17.NEXT | fixture-tested (`test_ti_engine::CorrelationTests`, `AcceptanceTests`) |
| 10.09 | Whenever a threat or vulnerability is received, determine | Is a relevant security update installed? | 119.10 | done v3.17.NEXT | fixture-tested (`test_ti_engine::CorrelationTests`, `AcceptanceTests`) |
| 10.10 | Whenever a threat or vulnerability is received, determine | Is the product supported? | 119.10 | done v3.17.NEXT | fixture-tested (`test_ti_engine::CorrelationTests`, `AcceptanceTests`) |
| 10.11 | Whenever a threat or vulnerability is received, determine | Are applicable compensating controls documented? | 119.10 | done v3.17.NEXT | fixture-tested (`test_ti_engine::CorrelationTests`, `AcceptanceTests`) |
| 10.12 | Whenever a threat or vulnerability is received, determine | Is exploitation occurring in the wild? | 119.10 | done v3.17.NEXT | fixture-tested (`test_ti_engine::CorrelationTests`, `AcceptanceTests`) |
| 10.13 | Whenever a threat or vulnerability is received, determine | How important is the affected business service? | 119.10 | done v3.17.NEXT | fixture-tested (`test_ti_engine::CorrelationTests`, `AcceptanceTests`) |
| 10.14 | Whenever a threat or vulnerability is received, determine | Who is responsible for remediation? | 119.10 | done v3.17.NEXT | fixture-tested (`test_ti_engine::CorrelationTests`, `AcceptanceTests`) |
| 10.15 | Whenever a threat or vulnerability is received, determine | What information is missing? | 119.10 | done v3.17.NEXT | fixture-tested (`test_ti_engine::CorrelationTests`, `AcceptanceTests`) |
| 10.16 | Whenever a threat or vulnerability is received, determine | What should a technician verify? | 119.10 | done v3.17.NEXT | fixture-tested (`test_ti_engine::CorrelationTests`, `AcceptanceTests`) |
| 10.17 |  | Use authorized inventory, documentation and existing integration evidence. | 119.10 | done v3.17.NEXT | fixture-tested (`test_ti_engine::CorrelationTests`, `AcceptanceTests`) |
| 10.18 |  | No unauthorized probing, exploit testing or active offensive scanning. | 119.10 | done v3.17.NEXT | fixture-tested (`test_ti_engine::CorrelationTests`, `AcceptanceTests`) |
| 10.19 |  | Matching must support exact matches, product family matches, version range matches, hardware matches, firmware matches, component matches and configuration applicability. | 119.10 | done v3.17.NEXT | fixture-tested (`test_ti_engine::CorrelationTests`, `AcceptanceTests`) |
| 10.20 |  | Use deterministic matching for confirmation. | 119.10 | done v3.17.NEXT | fixture-tested (`test_ti_engine::CorrelationTests`, `AcceptanceTests`) |
| 10.21 |  | Fuzzy matching and AI suggestions may identify possible matches but may not independently confirm vulnerability. | 119.10 | done v3.17.NEXT | fixture-tested (`test_ti_engine::CorrelationTests`, `AcceptanceTests`) |
| 10.22 |  | Use the existing threat intelligence status constants. | 119.10 | done v3.17.NEXT | fixture-tested (`test_ti_engine::CorrelationTests`, `AcceptanceTests`); scoring/constants.py INTEL_* (already used by 118.25) |
| 10.23 | Support | Confirmed affected | 119.10 | done v3.17.NEXT | fixture-tested (`test_ti_engine::CorrelationTests`, `AcceptanceTests`) |
| 10.24 | Support | Potentially affected | 119.10 | done v3.17.NEXT | fixture-tested (`test_ti_engine::CorrelationTests`, `AcceptanceTests`) |
| 10.25 | Support | Version unknown | 119.10 | done v3.17.NEXT | fixture-tested (`test_ti_engine::CorrelationTests`, `AcceptanceTests`) |
| 10.26 | Support | Patch status unknown | 119.10 | done v3.17.NEXT | fixture-tested (`test_ti_engine::CorrelationTests`, `AcceptanceTests`) |
| 10.27 | Support | Requires verification | 119.10 | done v3.17.NEXT | fixture-tested (`test_ti_engine::CorrelationTests`, `AcceptanceTests`) |
| 10.28 | Support | Mitigated | 119.10 | done v3.17.NEXT | fixture-tested (`test_ti_engine::CorrelationTests`, `AcceptanceTests`) |
| 10.29 | Support | Remediated | 119.10 | done v3.17.NEXT | fixture-tested (`test_ti_engine::CorrelationTests`, `AcceptanceTests`) |
| 10.30 | Support | Not affected | 119.10 | done v3.17.NEXT | fixture-tested (`test_ti_engine::CorrelationTests`, `AcceptanceTests`) |
| 10.31 |  | Clearly distinguish insufficient evidence, conflicting evidence and stale evidence. | 119.10 | done v3.17.NEXT | fixture-tested (`test_ti_engine::CorrelationTests`, `AcceptanceTests`) |
| 10.32 |  | A confirmed vulnerability does not establish compromise. | 119.10 | done v3.17.NEXT | fixture-tested (`test_ti_engine::CorrelationTests`, `AcceptanceTests`) |
| 10.33 |  | A firewall, WAF, geographic restriction or endpoint security product does not automatically establish remediation. | 119.10 | done v3.17.NEXT | fixture-tested (`test_ti_engine::CorrelationTests`, `AcceptanceTests`); safeguards listed as context only; never set mitigated/remediated automatically |
| 10.34 |  | Every match must include a human-readable explanation. | 119.10 | done v3.17.NEXT | fixture-tested (`test_ti_engine::CorrelationTests`, `AcceptanceTests`) |
| 10.35 |  | ABC Law | 119.10 | done v3.17.NEXT | fixture-tested (`test_ti_engine::CorrelationTests`, `AcceptanceTests`); acceptance example: explanation rendered for this fixture (test) |
| 10.36 |  | Threat: Critical Microsoft IIS vulnerability | 119.10 | done v3.17.NEXT | fixture-tested (`test_ti_engine::CorrelationTests`, `AcceptanceTests`) |
| 10.37 | Matching evidence | Microsoft Windows Server documented. | 119.10 | done v3.17.NEXT | fixture-tested (`test_ti_engine::CorrelationTests`, `AcceptanceTests`) |
| 10.38 | Matching evidence | IIS documented as an external service. | 119.10 | done v3.17.NEXT | fixture-tested (`test_ti_engine::CorrelationTests`, `AcceptanceTests`) |
| 10.39 | Matching evidence | Internet-facing access documented. | 119.10 | done v3.17.NEXT | fixture-tested (`test_ti_engine::CorrelationTests`, `AcceptanceTests`) |
| 10.40 | Matching evidence | Applicable security update could not be verified. | 119.10 | done v3.17.NEXT | fixture-tested (`test_ti_engine::CorrelationTests`, `AcceptanceTests`) |
| 10.41 | Matching evidence | No verified WAF protection recorded. | 119.10 | done v3.17.NEXT | fixture-tested (`test_ti_engine::CorrelationTests`, `AcceptanceTests`) |
| 10.42 | Matching evidence | Most recent inventory synchronization was three hours ago. | 119.10 | done v3.17.NEXT | fixture-tested (`test_ti_engine::CorrelationTests`, `AcceptanceTests`) |
| 10.43 |  | Potentially affected. | 119.10 | done v3.17.NEXT | fixture-tested (`test_ti_engine::CorrelationTests`, `AcceptanceTests`) |
| 10.44 |  | Verify the applicable operating system build, component requirements and vendor security update status. | 119.10 | done v3.17.NEXT | fixture-tested (`test_ti_engine::CorrelationTests`, `AcceptanceTests`) |
| 10.45 |  | Show links to all underlying evidence and source records. | 119.10 | done v3.17.NEXT | fixture-tested (`test_ti_engine::CorrelationTests`, `AcceptanceTests`) |

## 11. Non-Cve Threats

| # | Group | Requirement | Id | Status | Note |
|---|---|---|---|---|---|
| 11.01 |  | Do not limit intelligence to CVEs. | 119.10 | done v3.17.NEXT | fixture-tested (`test_ti_engine::NonCveTests`); product, industry and region; at most requires verification; ingested as threat records by 119.8 |
| 11.02 | Support correlation for | Emerging ransomware campaigns | 119.10 | done v3.17.NEXT | fixture-tested (`test_ti_engine::NonCveTests`); product, industry and region; at most requires verification; ingested as threat records by 119.8 |
| 11.03 | Support correlation for | Phishing campaigns | 119.10 | done v3.17.NEXT | fixture-tested (`test_ti_engine::NonCveTests`); product, industry and region; at most requires verification; ingested as threat records by 119.8 |
| 11.04 | Support correlation for | Business email compromise | 119.10 | done v3.17.NEXT | fixture-tested (`test_ti_engine::NonCveTests`); product, industry and region; at most requires verification; ingested as threat records by 119.8 |
| 11.05 | Support correlation for | MFA fatigue campaigns | 119.10 | done v3.17.NEXT | fixture-tested (`test_ti_engine::NonCveTests`); product, industry and region; at most requires verification; ingested as threat records by 119.8 |
| 11.06 | Support correlation for | Identity attacks | 119.10 | done v3.17.NEXT | fixture-tested (`test_ti_engine::NonCveTests`); product, industry and region; at most requires verification; ingested as threat records by 119.8 |
| 11.07 | Support correlation for | Supply-chain compromises | 119.10 | done v3.17.NEXT | fixture-tested (`test_ti_engine::NonCveTests`); product, industry and region; at most requires verification; ingested as threat records by 119.8 |
| 11.08 | Support correlation for | Compromised software vendors | 119.10 | done v3.17.NEXT | fixture-tested (`test_ti_engine::NonCveTests`); product, industry and region; at most requires verification; ingested as threat records by 119.8 |
| 11.09 | Support correlation for | Compromised RMM providers | 119.10 | done v3.17.NEXT | fixture-tested (`test_ti_engine::NonCveTests`); product, industry and region; at most requires verification; ingested as threat records by 119.8 |
| 11.10 | Support correlation for | Cloud platform security incidents | 119.10 | done v3.17.NEXT | fixture-tested (`test_ti_engine::NonCveTests`); product, industry and region; at most requires verification; ingested as threat records by 119.8 |
| 11.11 | Support correlation for | Data breaches affecting customer vendors | 119.10 | done v3.17.NEXT | fixture-tested (`test_ti_engine::NonCveTests`); product, industry and region; at most requires verification; ingested as threat records by 119.8 |
| 11.12 | Support correlation for | Authentication provider incidents | 119.10 | done v3.17.NEXT | fixture-tested (`test_ti_engine::NonCveTests`); product, industry and region; at most requires verification; ingested as threat records by 119.8 |
| 11.13 | Support correlation for | Malicious browser extensions | 119.10 | done v3.17.NEXT | fixture-tested (`test_ti_engine::NonCveTests`); product, industry and region; at most requires verification; ingested as threat records by 119.8 |
| 11.14 | Support correlation for | End-of-life announcements | 119.10 | done v3.17.NEXT | fixture-tested (`test_ti_engine::NonCveTests`); product, industry and region; at most requires verification; ingested as threat records by 119.8 |
| 11.15 | Support correlation for | Security update withdrawals | 119.10 | done v3.17.NEXT | fixture-tested (`test_ti_engine::NonCveTests`); product, industry and region; at most requires verification; ingested as threat records by 119.8 |
| 11.16 | Support correlation for | Defective security updates | 119.10 | done v3.17.NEXT | fixture-tested (`test_ti_engine::NonCveTests`); product, industry and region; at most requires verification; ingested as threat records by 119.8 |
| 11.17 | Support correlation for | Vendor security configuration recommendations | 119.10 | done v3.17.NEXT | fixture-tested (`test_ti_engine::NonCveTests`); product, industry and region; at most requires verification; ingested as threat records by 119.8 |
| 11.18 | Support correlation for | Industry-specific threats | 119.10 | done v3.17.NEXT | fixture-tested (`test_ti_engine::NonCveTests`); product, industry and region; at most requires verification; ingested as threat records by 119.8 |
| 11.19 | Support correlation for | Regional threats | 119.10 | done v3.17.NEXT | fixture-tested (`test_ti_engine::NonCveTests`); product, industry and region; at most requires verification; ingested as threat records by 119.8 |
| 11.20 | Support correlation for | Critical service provider outages | 119.10 | done v3.17.NEXT | fixture-tested (`test_ti_engine::NonCveTests`); product, industry and region; at most requires verification; ingested as threat records by 119.8 |
| 11.21 |  | A significant Microsoft 365 phishing campaign is reported. | 119.10 | done v3.17.NEXT | fixture-tested (`test_ti_engine::NonCveTests`); product, industry and region; at most requires verification |
| 11.22 |  | Identify customers using Microsoft 365. | 119.10 | done v3.17.NEXT | fixture-tested (`test_ti_engine::NonCveTests`); product, industry and region; at most requires verification |
| 11.23 |  | Determine documented MFA coverage, conditional access, email security and other relevant safeguards where known. | 119.10 | done v3.17.NEXT | fixture-tested (`test_ti_engine::NonCveTests`); product, industry and region; at most requires verification |
| 11.24 |  | Recommend appropriate verification or awareness actions. | 119.10 | done v3.17.NEXT | fixture-tested (`test_ti_engine::NonCveTests`); product, industry and region; at most requires verification |
| 11.25 |  | Do not imply that a customer has been compromised simply because they use a targeted product. | 119.10 | done v3.17.NEXT | fixture-tested (`test_ti_engine::NonCveTests`); product, industry and region; at most requires verification |

## 12. Global Security Dashboard

| # | Group | Requirement | Id | Status | Note |
|---|---|---|---|---|---|
| 12.01 |  | Add a polished Threat Intelligence area under Security. | 119.13 | done v3.17.NEXT | `views_ti` overview / news / explorer; `threat_exposure/tests/test_ti_ui.py::OverviewTests`, `ExplorerTests`, `NewsfeedTests` |
| 12.02 | Include | Threat Intelligence Overview | 119.13 | done v3.17.NEXT | `views_ti` overview / news / explorer; `threat_exposure/tests/test_ti_ui.py::OverviewTests`, `ExplorerTests`, `NewsfeedTests` |
| 12.03 | Include | Live Threat Newsfeed | 119.13 | done v3.17.NEXT | `views_ti` overview / news / explorer; `threat_exposure/tests/test_ti_ui.py::OverviewTests`, `ExplorerTests`, `NewsfeedTests` |
| 12.04 | Include | CVE Explorer | 119.13 | done v3.17.NEXT | `views_ti` overview / news / explorer; `threat_exposure/tests/test_ti_ui.py::OverviewTests`, `ExplorerTests`, `NewsfeedTests` |
| 12.05 | Include | Customer Impact | 119.13 | done v3.17.NEXT | `views_ti` overview / news / explorer; `threat_exposure/tests/test_ti_ui.py::OverviewTests`, `ExplorerTests`, `NewsfeedTests` |
| 12.06 | Include | Affected Assets | 119.13 | done v3.17.NEXT | `views_ti` overview / news / explorer; `threat_exposure/tests/test_ti_ui.py::OverviewTests`, `ExplorerTests`, `NewsfeedTests` |
| 12.07 | Include | Active Exploitation | 119.13 | done v3.17.NEXT | `views_ti` overview / news / explorer; `threat_exposure/tests/test_ti_ui.py::OverviewTests`, `ExplorerTests`, `NewsfeedTests` |
| 12.08 | Include | Remediation Campaigns | 119.13 | partial v3.17.NEXT — campaign pages come with 119.18 and are linked from the area then |  |
| 12.09 | Include | Verification Queue | 119.13 | partial v3.17.NEXT — the verification queue page comes with 119.16 |  |
| 12.10 | Include | Documentation Gaps | 119.13 | partial v3.17.NEXT — the documentation gaps page comes with 119.16 |  |
| 12.11 | Include | Watchlists | 119.13 | done v3.17.NEXT | `views_ti` overview / news / explorer; `threat_exposure/tests/test_ti_ui.py::OverviewTests`, `ExplorerTests`, `NewsfeedTests` |
| 12.12 | Include | Intelligence Sources | 119.13 | done v3.17.NEXT | `views_ti` overview / news / explorer; `threat_exposure/tests/test_ti_ui.py::OverviewTests`, `ExplorerTests`, `NewsfeedTests` |
| 12.13 | Include | Integration Health | 119.13 | partial v3.17.NEXT — feed health KPI and the capability registry link; the health page is 119.29 |  |
| 12.14 | Include | Reports | 119.13 | partial v3.17.NEXT — reports come with 119.28 |  |
| 12.15 | Include | Settings | 119.13 | done v3.17.NEXT | `views_ti` overview / news / explorer; `threat_exposure/tests/test_ti_ui.py::OverviewTests`, `ExplorerTests`, `NewsfeedTests` |
| 12.16 | Display compact KPI cards for | New critical threats | 119.13 | done v3.17.NEXT | `views_ti` overview / news / explorer; `threat_exposure/tests/test_ti_ui.py::OverviewTests`, `ExplorerTests`, `NewsfeedTests` |
| 12.17 | Display compact KPI cards for | New high-severity threats | 119.13 | done v3.17.NEXT | `views_ti` overview / news / explorer; `threat_exposure/tests/test_ti_ui.py::OverviewTests`, `ExplorerTests`, `NewsfeedTests` |
| 12.18 | Display compact KPI cards for | Known exploited vulnerabilities | 119.13 | done v3.17.NEXT | `views_ti` overview / news / explorer; `threat_exposure/tests/test_ti_ui.py::OverviewTests`, `ExplorerTests`, `NewsfeedTests` |
| 12.19 | Display compact KPI cards for | Potentially affected customers | 119.13 | done v3.17.NEXT | `views_ti` overview / news / explorer; `threat_exposure/tests/test_ti_ui.py::OverviewTests`, `ExplorerTests`, `NewsfeedTests` |
| 12.20 | Display compact KPI cards for | Confirmed affected customers | 119.13 | done v3.17.NEXT | `views_ti` overview / news / explorer; `threat_exposure/tests/test_ti_ui.py::OverviewTests`, `ExplorerTests`, `NewsfeedTests` |
| 12.21 | Display compact KPI cards for | Affected assets | 119.13 | done v3.17.NEXT | `views_ti` overview / news / explorer; `threat_exposure/tests/test_ti_ui.py::OverviewTests`, `ExplorerTests`, `NewsfeedTests` |
| 12.22 | Display compact KPI cards for | Internet-facing affected services | 119.13 | done v3.17.NEXT | `views_ti` overview / news / explorer; `threat_exposure/tests/test_ti_ui.py::OverviewTests`, `ExplorerTests`, `NewsfeedTests` |
| 12.23 | Display compact KPI cards for | Missing critical patches | 119.13 | done v3.17.NEXT | `views_ti` overview / news / explorer; `threat_exposure/tests/test_ti_ui.py::OverviewTests`, `ExplorerTests`, `NewsfeedTests` |
| 12.24 | Display compact KPI cards for | Unverified assets | 119.13 | done v3.17.NEXT | `views_ti` overview / news / explorer; `threat_exposure/tests/test_ti_ui.py::OverviewTests`, `ExplorerTests`, `NewsfeedTests` |
| 12.25 | Display compact KPI cards for | Overdue remediation | 119.13 | done v3.17.NEXT | `views_ti` overview / news / explorer; `threat_exposure/tests/test_ti_ui.py::OverviewTests`, `ExplorerTests`, `NewsfeedTests` |
| 12.26 | Display compact KPI cards for | Remediated threats | 119.13 | done v3.17.NEXT | `views_ti` overview / news / explorer; `threat_exposure/tests/test_ti_ui.py::OverviewTests`, `ExplorerTests`, `NewsfeedTests` |
| 12.27 | Display compact KPI cards for | Customers with insufficient information | 119.13 | done v3.17.NEXT | `views_ti` overview / news / explorer; `threat_exposure/tests/test_ti_ui.py::OverviewTests`, `ExplorerTests`, `NewsfeedTests` |
| 12.28 | Display compact KPI cards for | Failed intelligence feeds | 119.13 | done v3.17.NEXT | `views_ti` overview / news / explorer; `threat_exposure/tests/test_ti_ui.py::OverviewTests`, `ExplorerTests`, `NewsfeedTests` |
| 12.29 | Display compact KPI cards for | Stale integrations | 119.13 | done v3.17.NEXT | `views_ti` overview / news / explorer; `threat_exposure/tests/test_ti_ui.py::OverviewTests`, `ExplorerTests`, `NewsfeedTests` |
| 12.30 |  | Make every KPI clickable and drillable. | 119.13 | done v3.17.NEXT | `views_ti` overview / news / explorer; `threat_exposure/tests/test_ti_ui.py::OverviewTests`, `ExplorerTests`, `NewsfeedTests` |
| 12.31 |  | Default view should prioritize threats relevant to the MSP's customers. | 119.13 | done v3.17.NEXT | `views_ti` overview / news / explorer; `threat_exposure/tests/test_ti_ui.py::OverviewTests`, `ExplorerTests`, `NewsfeedTests` |
| 12.32 |  | Provide an option to view all intelligence. | 119.13 | done v3.17.NEXT | `views_ti` overview / news / explorer; `threat_exposure/tests/test_ti_ui.py::OverviewTests`, `ExplorerTests`, `NewsfeedTests` |
| 12.33 | Support filtering by | Customer | 119.13 | done v3.17.NEXT | `views_ti` overview / news / explorer; `threat_exposure/tests/test_ti_ui.py::OverviewTests`, `ExplorerTests`, `NewsfeedTests` |
| 12.34 | Support filtering by | Vendor | 119.13 | done v3.17.NEXT | `views_ti` overview / news / explorer; `threat_exposure/tests/test_ti_ui.py::OverviewTests`, `ExplorerTests`, `NewsfeedTests` |
| 12.35 | Support filtering by | Product | 119.13 | done v3.17.NEXT | `views_ti` overview / news / explorer; `threat_exposure/tests/test_ti_ui.py::OverviewTests`, `ExplorerTests`, `NewsfeedTests` |
| 12.36 | Support filtering by | Hardware | 119.13 | done v3.17.NEXT | `views_ti` overview / news / explorer; `threat_exposure/tests/test_ti_ui.py::OverviewTests`, `ExplorerTests`, `NewsfeedTests` |
| 12.37 | Support filtering by | Software | 119.13 | done v3.17.NEXT | `views_ti` overview / news / explorer; `threat_exposure/tests/test_ti_ui.py::OverviewTests`, `ExplorerTests`, `NewsfeedTests` |
| 12.38 | Support filtering by | Severity | 119.13 | done v3.17.NEXT | `views_ti` overview / news / explorer; `threat_exposure/tests/test_ti_ui.py::OverviewTests`, `ExplorerTests`, `NewsfeedTests` |
| 12.39 | Support filtering by | Exploitation status | 119.13 | done v3.17.NEXT | `views_ti` overview / news / explorer; `threat_exposure/tests/test_ti_ui.py::OverviewTests`, `ExplorerTests`, `NewsfeedTests` |
| 12.40 | Support filtering by | CVSS | 119.13 | done v3.17.NEXT | `views_ti` overview / news / explorer; `threat_exposure/tests/test_ti_ui.py::OverviewTests`, `ExplorerTests`, `NewsfeedTests` |
| 12.41 | Support filtering by | EPSS | 119.13 | done v3.17.NEXT | `views_ti` overview / news / explorer; `threat_exposure/tests/test_ti_ui.py::OverviewTests`, `ExplorerTests`, `NewsfeedTests` |
| 12.42 | Support filtering by | Industry | 119.13 | done v3.17.NEXT | `views_ti` overview / news / explorer; `threat_exposure/tests/test_ti_ui.py::OverviewTests`, `ExplorerTests`, `NewsfeedTests` |
| 12.43 | Support filtering by | Internet exposure | 119.13 | done v3.17.NEXT | `views_ti` overview / news / explorer; `threat_exposure/tests/test_ti_ui.py::OverviewTests`, `ExplorerTests`, `NewsfeedTests` |
| 12.44 | Support filtering by | Confidence | 119.13 | done v3.17.NEXT | `views_ti` overview / news / explorer; `threat_exposure/tests/test_ti_ui.py::OverviewTests`, `ExplorerTests`, `NewsfeedTests` |
| 12.45 | Support filtering by | Assigned technician | 119.13 | done v3.17.NEXT | `views_ti` overview / news / explorer; `threat_exposure/tests/test_ti_ui.py::OverviewTests`, `ExplorerTests`, `NewsfeedTests` |
| 12.46 | Support filtering by | SLA status | 119.13 | done v3.17.NEXT | `views_ti` overview / news / explorer; `threat_exposure/tests/test_ti_ui.py::OverviewTests`, `ExplorerTests`, `NewsfeedTests` |
| 12.47 | Support filtering by | Publication date | 119.13 | done v3.17.NEXT | `views_ti` overview / news / explorer; `threat_exposure/tests/test_ti_ui.py::OverviewTests`, `ExplorerTests`, `NewsfeedTests` |
| 12.48 | Support filtering by | Remediation status | 119.13 | done v3.17.NEXT | `views_ti` overview / news / explorer; `threat_exposure/tests/test_ti_ui.py::OverviewTests`, `ExplorerTests`, `NewsfeedTests` |
| 12.49 | Support filtering by | Integration source | 119.13 | done v3.17.NEXT | `views_ti` overview / news / explorer; `threat_exposure/tests/test_ti_ui.py::OverviewTests`, `ExplorerTests`, `NewsfeedTests` |
| 12.50 |  | Support saved views, persistent filters, sorting, search, pagination and exports. | 119.13 | done v3.17.NEXT | `views_ti` overview / news / explorer; `threat_exposure/tests/test_ti_ui.py::OverviewTests`, `ExplorerTests`, `NewsfeedTests` |

## 13. Live Threat Newsfeed

| # | Group | Requirement | Id | Status | Note |
|---|---|---|---|---|---|
| 13.01 |  | Create a professional, compact, continuously updated security intelligence feed. | 119.13 | done v3.17.NEXT | `views_ti.newsfeed` / `threat_detail` / `triage.py`; `threat_exposure/tests/test_ti_ui.py::NewsfeedTests`, `ThreatDetailTests`, `TriageTests` |
| 13.02 | Each entry should display | Headline | 119.13 | done v3.17.NEXT | `views_ti.newsfeed` / `threat_detail` / `triage.py`; `threat_exposure/tests/test_ti_ui.py::NewsfeedTests`, `ThreatDetailTests`, `TriageTests` |
| 13.03 | Each entry should display | Severity | 119.13 | done v3.17.NEXT | `views_ti.newsfeed` / `threat_detail` / `triage.py`; `threat_exposure/tests/test_ti_ui.py::NewsfeedTests`, `ThreatDetailTests`, `TriageTests` |
| 13.04 | Each entry should display | Publication date and time | 119.13 | done v3.17.NEXT | `views_ti.newsfeed` / `threat_detail` / `triage.py`; `threat_exposure/tests/test_ti_ui.py::NewsfeedTests`, `ThreatDetailTests`, `TriageTests` |
| 13.05 | Each entry should display | Last update | 119.13 | done v3.17.NEXT | `views_ti.newsfeed` / `threat_detail` / `triage.py`; `threat_exposure/tests/test_ti_ui.py::NewsfeedTests`, `ThreatDetailTests`, `TriageTests` |
| 13.06 | Each entry should display | Source | 119.13 | done v3.17.NEXT | `views_ti.newsfeed` / `threat_detail` / `triage.py`; `threat_exposure/tests/test_ti_ui.py::NewsfeedTests`, `ThreatDetailTests`, `TriageTests` |
| 13.07 | Each entry should display | CVE identifiers | 119.13 | done v3.17.NEXT | `views_ti.newsfeed` / `threat_detail` / `triage.py`; `threat_exposure/tests/test_ti_ui.py::NewsfeedTests`, `ThreatDetailTests`, `TriageTests` |
| 13.08 | Each entry should display | Known exploitation badge | 119.13 | done v3.17.NEXT | `views_ti.newsfeed` / `threat_detail` / `triage.py`; `threat_exposure/tests/test_ti_ui.py::NewsfeedTests`, `ThreatDetailTests`, `TriageTests` |
| 13.09 | Each entry should display | Ransomware association | 119.13 | done v3.17.NEXT | `views_ti.newsfeed` / `threat_detail` / `triage.py`; `threat_exposure/tests/test_ti_ui.py::NewsfeedTests`, `ThreatDetailTests`, `TriageTests` |
| 13.10 | Each entry should display | Affected products | 119.13 | done v3.17.NEXT | `views_ti.newsfeed` / `threat_detail` / `triage.py`; `threat_exposure/tests/test_ti_ui.py::NewsfeedTests`, `ThreatDetailTests`, `TriageTests` |
| 13.11 | Each entry should display | Number of potentially affected customers | 119.13 | done v3.17.NEXT | `views_ti.newsfeed` / `threat_detail` / `triage.py`; `threat_exposure/tests/test_ti_ui.py::NewsfeedTests`, `ThreatDetailTests`, `TriageTests` |
| 13.12 | Each entry should display | Number of confirmed affected customers | 119.13 | done v3.17.NEXT | `views_ti.newsfeed` / `threat_detail` / `triage.py`; `threat_exposure/tests/test_ti_ui.py::NewsfeedTests`, `ThreatDetailTests`, `TriageTests` |
| 13.13 | Each entry should display | Number of affected assets | 119.13 | done v3.17.NEXT | `views_ti.newsfeed` / `threat_detail` / `triage.py`; `threat_exposure/tests/test_ti_ui.py::NewsfeedTests`, `ThreatDetailTests`, `TriageTests` |
| 13.14 | Each entry should display | Number of unresolved verification items | 119.13 | done v3.17.NEXT | `views_ti.newsfeed` / `threat_detail` / `triage.py`; `threat_exposure/tests/test_ti_ui.py::NewsfeedTests`, `ThreatDetailTests`, `TriageTests` |
| 13.15 | Each entry should display | Remediation progress | 119.13 | done v3.17.NEXT | `views_ti.newsfeed` / `threat_detail` / `triage.py`; `threat_exposure/tests/test_ti_ui.py::NewsfeedTests`, `ThreatDetailTests`, `TriageTests` |
| 13.16 | Each entry should display | Assigned technician | 119.13 | done v3.17.NEXT | `views_ti.newsfeed` / `threat_detail` / `triage.py`; `threat_exposure/tests/test_ti_ui.py::NewsfeedTests`, `ThreatDetailTests`, `TriageTests` |
| 13.17 | Each entry should display | Quick actions | 119.13 | done v3.17.NEXT | `views_ti.newsfeed` / `threat_detail` / `triage.py`; `threat_exposure/tests/test_ti_ui.py::NewsfeedTests`, `ThreatDetailTests`, `TriageTests` |
| 13.18 |  | Clicking an entry must open a detailed advisory view. | 119.14 | done v3.17.NEXT | `views_ti.newsfeed` / `threat_detail` / `triage.py`; `threat_exposure/tests/test_ti_ui.py::NewsfeedTests`, `ThreatDetailTests`, `TriageTests` |
| 13.19 | Include tabs for | Overview | 119.14 | done v3.17.NEXT | `views_ti.newsfeed` / `threat_detail` / `triage.py`; `threat_exposure/tests/test_ti_ui.py::NewsfeedTests`, `ThreatDetailTests`, `TriageTests` |
| 13.20 | Include tabs for | Customer Impact | 119.14 | done v3.17.NEXT | `views_ti.newsfeed` / `threat_detail` / `triage.py`; `threat_exposure/tests/test_ti_ui.py::NewsfeedTests`, `ThreatDetailTests`, `TriageTests` |
| 13.21 | Include tabs for | Affected Assets | 119.14 | done v3.17.NEXT | `views_ti.newsfeed` / `threat_detail` / `triage.py`; `threat_exposure/tests/test_ti_ui.py::NewsfeedTests`, `ThreatDetailTests`, `TriageTests` |
| 13.22 | Include tabs for | Exposure and Safeguards | 119.14 | done v3.17.NEXT | `views_ti.newsfeed` / `threat_detail` / `triage.py`; `threat_exposure/tests/test_ti_ui.py::NewsfeedTests`, `ThreatDetailTests`, `TriageTests` |
| 13.23 | Include tabs for | Remediation | 119.14 | done v3.17.NEXT | `views_ti.newsfeed` / `threat_detail` / `triage.py`; `threat_exposure/tests/test_ti_ui.py::NewsfeedTests`, `ThreatDetailTests`, `TriageTests` |
| 13.24 | Include tabs for | Tickets | 119.14 | done v3.17.NEXT | `views_ti.newsfeed` / `threat_detail` / `triage.py`; `threat_exposure/tests/test_ti_ui.py::NewsfeedTests`, `ThreatDetailTests`, `TriageTests` |
| 13.25 | Include tabs for | Timeline | 119.14 | done v3.17.NEXT | `views_ti.newsfeed` / `threat_detail` / `triage.py`; `threat_exposure/tests/test_ti_ui.py::NewsfeedTests`, `ThreatDetailTests`, `TriageTests` |
| 13.26 | Include tabs for | Evidence | 119.14 | done v3.17.NEXT | `views_ti.newsfeed` / `threat_detail` / `triage.py`; `threat_exposure/tests/test_ti_ui.py::NewsfeedTests`, `ThreatDetailTests`, `TriageTests` |
| 13.27 | Include tabs for | Sources | 119.14 | done v3.17.NEXT | `views_ti.newsfeed` / `threat_detail` / `triage.py`; `threat_exposure/tests/test_ti_ui.py::NewsfeedTests`, `ThreatDetailTests`, `TriageTests` |
| 13.28 |  | Allow technicians to follow, acknowledge, assign, investigate, bookmark and dismiss advisories with appropriate permissions. | 119.14 | done v3.17.NEXT | `views_ti.newsfeed` / `threat_detail` / `triage.py`; `threat_exposure/tests/test_ti_ui.py::NewsfeedTests`, `ThreatDetailTests`, `TriageTests` |
| 13.29 |  | Dismissals must be audited, scoped and reviewable. | 119.14 | done v3.17.NEXT | `views_ti.newsfeed` / `threat_detail` / `triage.py`; `threat_exposure/tests/test_ti_ui.py::NewsfeedTests`, `ThreatDetailTests`, `TriageTests` |
| 13.30 |  | A newly revised advisory or material change in exploitation status must be capable of reopening the review. | 119.14 | done v3.17.NEXT | `views_ti.newsfeed` / `threat_detail` / `triage.py`; `threat_exposure/tests/test_ti_ui.py::NewsfeedTests`, `ThreatDetailTests`, `TriageTests` |

## 14. Customer 360 Integration

| # | Group | Requirement | Id | Status | Note |
|---|---|---|---|---|---|
| 14.01 |  | Integrate threat intelligence directly into Customer 360. | 119.15 | done v3.17.NEXT | `ti_views_data.customer_summary` / `customer_timeline`, `threat_intel_summary` / `threat_intel_record_panel` tags; `threat_exposure/tests/test_ti_ui.py::RecordPanelTests` |
| 14.02 |  | Add a compact summary to each customer's main overview and a dedicated Threat Intelligence section integrated with Threat & Exposure. | 119.15 | done v3.17.NEXT | `ti_views_data.customer_summary` / `customer_timeline`, `threat_intel_summary` / `threat_intel_record_panel` tags; `threat_exposure/tests/test_ti_ui.py::RecordPanelTests` |
| 14.03 | Display | Current risk score | 119.15 | done v3.17.NEXT | `ti_views_data.customer_summary` / `customer_timeline`, `threat_intel_summary` / `threat_intel_record_panel` tags; `threat_exposure/tests/test_ti_ui.py::RecordPanelTests` |
| 14.04 | Display | Previous risk score | 119.15 | done v3.17.NEXT | `ti_views_data.customer_summary` / `customer_timeline`, `threat_intel_summary` / `threat_intel_record_panel` tags; `threat_exposure/tests/test_ti_ui.py::RecordPanelTests` |
| 14.05 | Display | Risk trend | 119.15 | done v3.17.NEXT | `ti_views_data.customer_summary` / `customer_timeline`, `threat_intel_summary` / `threat_intel_record_panel` tags; `threat_exposure/tests/test_ti_ui.py::RecordPanelTests` |
| 14.06 | Display | Relevant new threats | 119.15 | done v3.17.NEXT | `ti_views_data.customer_summary` / `customer_timeline`, `threat_intel_summary` / `threat_intel_record_panel` tags; `threat_exposure/tests/test_ti_ui.py::RecordPanelTests` |
| 14.07 | Display | Confirmed vulnerabilities | 119.15 | done v3.17.NEXT | `ti_views_data.customer_summary` / `customer_timeline`, `threat_intel_summary` / `threat_intel_record_panel` tags; `threat_exposure/tests/test_ti_ui.py::RecordPanelTests` |
| 14.08 | Display | Potential vulnerabilities | 119.15 | done v3.17.NEXT | `ti_views_data.customer_summary` / `customer_timeline`, `threat_intel_summary` / `threat_intel_record_panel` tags; `threat_exposure/tests/test_ti_ui.py::RecordPanelTests` |
| 14.09 | Display | Known exploited vulnerabilities | 119.15 | done v3.17.NEXT | `ti_views_data.customer_summary` / `customer_timeline`, `threat_intel_summary` / `threat_intel_record_panel` tags; `threat_exposure/tests/test_ti_ui.py::RecordPanelTests` |
| 14.10 | Display | Affected external services | 119.15 | done v3.17.NEXT | `ti_views_data.customer_summary` / `customer_timeline`, `threat_intel_summary` / `threat_intel_record_panel` tags; `threat_exposure/tests/test_ti_ui.py::RecordPanelTests` |
| 14.11 | Display | Affected assets | 119.15 | done v3.17.NEXT | `ti_views_data.customer_summary` / `customer_timeline`, `threat_intel_summary` / `threat_intel_record_panel` tags; `threat_exposure/tests/test_ti_ui.py::RecordPanelTests` |
| 14.12 | Display | Missing critical patches | 119.15 | done v3.17.NEXT | `ti_views_data.customer_summary` / `customer_timeline`, `threat_intel_summary` / `threat_intel_record_panel` tags; `threat_exposure/tests/test_ti_ui.py::RecordPanelTests` |
| 14.13 | Display | Missing inventory information | 119.15 | done v3.17.NEXT | `ti_views_data.customer_summary` / `customer_timeline`, `threat_intel_summary` / `threat_intel_record_panel` tags; `threat_exposure/tests/test_ti_ui.py::RecordPanelTests` |
| 14.14 | Display | Open remediation tickets | 119.15 | done v3.17.NEXT | `ti_views_data.customer_summary` / `customer_timeline`, `threat_intel_summary` / `threat_intel_record_panel` tags; `threat_exposure/tests/test_ti_ui.py::RecordPanelTests` |
| 14.15 | Display | Overdue remediation | 119.15 | done v3.17.NEXT | `ti_views_data.customer_summary` / `customer_timeline`, `threat_intel_summary` / `threat_intel_record_panel` tags; `threat_exposure/tests/test_ti_ui.py::RecordPanelTests` |
| 14.16 | Display | Intelligence coverage | 119.15 | done v3.17.NEXT | `ti_views_data.customer_summary` / `customer_timeline`, `threat_intel_summary` / `threat_intel_record_panel` tags; `threat_exposure/tests/test_ti_ui.py::RecordPanelTests` |
| 14.17 | Display | Evidence freshness | 119.15 | done v3.17.NEXT | `ti_views_data.customer_summary` / `customer_timeline`, `threat_intel_summary` / `threat_intel_record_panel` tags; `threat_exposure/tests/test_ti_ui.py::RecordPanelTests` |
| 14.18 | Display | Last assessment date | 119.15 | done v3.17.NEXT | `ti_views_data.customer_summary` / `customer_timeline`, `threat_intel_summary` / `threat_intel_record_panel` tags; `threat_exposure/tests/test_ti_ui.py::RecordPanelTests` |
| 14.19 |  | Provide drill-downs into affected hardware, software, services, locations and vendors. | 119.15 | partial v3.17.NEXT — drill-down by customer, product, vendor, hardware / software and service through the explorer; by location not yet |  |
| 14.20 |  | Every relevant asset, external service and application detail page should show associated threat intelligence. | 119.15 | partial v3.17.NEXT — asset and external service pages; business application pages need an application link on matches |  |
| 14.21 |  | Add customer-specific intelligence timelines. | 119.15 | done v3.17.NEXT | `ti_views_data.customer_summary` / `customer_timeline`, `threat_intel_summary` / `threat_intel_record_panel` tags; `threat_exposure/tests/test_ti_ui.py::RecordPanelTests` |
| 14.22 |  | Allow a technician to see exactly why a customer was flagged and why their risk score changed. | 119.15 | done v3.17.NEXT | `ti_views_data.customer_summary` / `customer_timeline`, `threat_intel_summary` / `threat_intel_record_panel` tags; `threat_exposure/tests/test_ti_ui.py::RecordPanelTests` |

## 15. Dynamic Risk Scoring

| # | Group | Requirement | Id | Status | Note |
|---|---|---|---|---|---|
| 15.01 |  | Integrate with the existing Threat & Exposure Assessment scoring engine. | 119.11 | done v3.17.NEXT | fixture-tested (`test_ti_engine::ScoringTests`) |
| 15.02 |  | Higher score means higher risk. | 119.11 | done v3.17.NEXT | fixture-tested (`test_ti_engine::ScoringTests`) |
| 15.03 |  | 0 = minimal assessed risk 100 = maximum assessed risk | 119.11 | done v3.17.NEXT | fixture-tested (`test_ti_engine::ScoringTests`); existing engine convention (tea-2026.1) |
| 15.04 |  | Insufficient information must never be presented as zero risk. | 119.11 | done v3.17.NEXT | fixture-tested (`test_ti_engine::ScoringTests`); AUDIT B5 closed: uncertain statuses add a small bump, widen the range and lower coverage and confidence |
| 15.05 | Consider | Vulnerability severity | 119.11 | done v3.17.NEXT | fixture-tested (`test_ti_engine::ScoringTests`) |
| 15.06 | Consider | Exploitation probability | 119.11 | done v3.17.NEXT | fixture-tested (`test_ti_engine::ScoringTests`) |
| 15.07 | Consider | Known active exploitation | 119.11 | done v3.17.NEXT | fixture-tested (`test_ti_engine::ScoringTests`) |
| 15.08 | Consider | Ransomware association | 119.11 | done v3.17.NEXT | fixture-tested (`test_ti_engine::ScoringTests`) |
| 15.09 | Consider | External accessibility | 119.11 | done v3.17.NEXT | fixture-tested (`test_ti_engine::ScoringTests`) |
| 15.10 | Consider | Authentication requirements | 119.11 | done v3.17.NEXT | fixture-tested (`test_ti_engine::ScoringTests`) |
| 15.11 | Consider | Business criticality | 119.11 | done v3.17.NEXT | fixture-tested (`test_ti_engine::ScoringTests`) |
| 15.12 | Consider | Sensitive information | 119.11 | partial v3.17.NEXT — through the scope criticality and the 118 business profile weights; no per-threat data-sensitivity factor |  |
| 15.13 | Consider | Applicable security controls | 119.11 | done v3.17.NEXT | fixture-tested (`test_ti_engine::ScoringTests`) |
| 15.14 | Consider | Verified mitigation | 119.11 | done v3.17.NEXT | fixture-tested (`test_ti_engine::ScoringTests`) |
| 15.15 | Consider | Patch availability | 119.11 | done v3.17.NEXT | fixture-tested (`test_ti_engine::ScoringTests`) |
| 15.16 | Consider | Patch age | 119.11 | done v3.17.NEXT | fixture-tested (`test_ti_engine::ScoringTests`) |
| 15.17 | Consider | Evidence confidence | 119.11 | done v3.17.NEXT | fixture-tested (`test_ti_engine::ScoringTests`) |
| 15.18 | Consider | Evidence freshness | 119.11 | done v3.17.NEXT | fixture-tested (`test_ti_engine::ScoringTests`) |
| 15.19 | Consider | Number and importance of affected assets | 119.11 | partial v3.17.NEXT — affected item count carried per contribution and shown; scope criticality weighs importance; the count does not scale the bump |  |
| 15.20 | Consider | Existing security incidents | 119.11 | planned | existing security incidents are not an engine input yet |
| 15.21 |  | Avoid double-counting the same threat from multiple feeds, integrations, findings and tickets. | 119.11 | done v3.17.NEXT | fixture-tested (`test_ti_engine::ScoringTests`) |
| 15.22 |  | Do not allow duplicate news stories to increase risk. | 119.11 | done v3.17.NEXT | fixture-tested (`test_ti_engine::ScoringTests`) |
| 15.23 | Maintain separate measures for | Inherent risk | 119.11 | done v3.17.NEXT | fixture-tested (`test_ti_engine::ScoringTests`) |
| 15.24 | Maintain separate measures for | Residual risk | 119.11 | done v3.17.NEXT | fixture-tested (`test_ti_engine::ScoringTests`) |
| 15.25 | Maintain separate measures for | Assessment completeness | 119.11 | done v3.17.NEXT | fixture-tested (`test_ti_engine::ScoringTests`) |
| 15.26 | Maintain separate measures for | Evidence confidence | 119.11 | done v3.17.NEXT | fixture-tested (`test_ti_engine::ScoringTests`) |
| 15.27 | Maintain separate measures for | Threat intelligence coverage | 119.11 | done v3.17.NEXT | fixture-tested (`test_ti_engine::ScoringTests`) |
| 15.28 |  | Preserve the existing distinction between customer health and security risk. | 119.11 | done v3.17.NEXT | fixture-tested (`test_ti_engine::ScoringTests`) |
| 15.29 |  | Provide a detailed "Why this score?" explanation. | 119.11 | done v3.17.NEXT | fixture-tested (`test_ti_engine::ScoringTests`) |
| 15.30 |  | Store historical snapshots and meaningful changes. | 119.11 | done v3.17.NEXT | fixture-tested (`test_ti_engine::ScoringTests`) |
| 15.31 |  | AI must not independently calculate or determine the authoritative risk score. | 119.11 | done v3.17.NEXT | fixture-tested (`test_ti_engine::ScoringTests`) |

## 16. Automatic Reassessment

| # | Group | Requirement | Id | Status | Note |
|---|---|---|---|---|---|
| 16.01 | Automatically reassess relevant customers when | A new advisory is received | 119.12 | done v3.17.NEXT | fixture-tested (`test_ti_engine::ReassessTests`) |
| 16.02 | Automatically reassess relevant customers when | An advisory is revised | 119.12 | done v3.17.NEXT | fixture-tested (`test_ti_engine::ReassessTests`) |
| 16.03 | Automatically reassess relevant customers when | Exploitation becomes known | 119.12 | done v3.17.NEXT | fixture-tested (`test_ti_engine::ReassessTests`) |
| 16.04 | Automatically reassess relevant customers when | EPSS changes materially | 119.12 | done v3.17.NEXT | fixture-tested (`test_ti_engine::ReassessTests`) |
| 16.05 | Automatically reassess relevant customers when | A vendor publishes a fix | 119.12 | done v3.17.NEXT | fixture-tested (`test_ti_engine::ReassessTests`) |
| 16.06 | Automatically reassess relevant customers when | A new customer is onboarded | 119.12 | done v3.17.NEXT | fixture-tested (`test_ti_engine::ReassessTests`) |
| 16.07 | Automatically reassess relevant customers when | An asset is added | 119.12 | done v3.17.NEXT | fixture-tested (`test_ti_engine::ReassessTests`) |
| 16.08 | Automatically reassess relevant customers when | Software is installed or removed | 119.12 | done v3.17.NEXT | fixture-tested (`test_ti_engine::ReassessTests`) |
| 16.09 | Automatically reassess relevant customers when | Firmware changes | 119.12 | done v3.17.NEXT | fixture-tested (`test_ti_engine::ReassessTests`) |
| 16.10 | Automatically reassess relevant customers when | A security update is installed | 119.12 | done v3.17.NEXT | fixture-tested (`test_ti_engine::ReassessTests`) |
| 16.11 | Automatically reassess relevant customers when | A new external service is documented | 119.12 | done v3.17.NEXT | fixture-tested (`test_ti_engine::ReassessTests`) |
| 16.12 | Automatically reassess relevant customers when | A firewall observation changes | 119.12 | done v3.17.NEXT | fixture-tested (`test_ti_engine::ReassessTests`) |
| 16.13 | Automatically reassess relevant customers when | A security control changes | 119.12 | done v3.17.NEXT | fixture-tested (`test_ti_engine::ReassessTests`) |
| 16.14 | Automatically reassess relevant customers when | An integration synchronizes | 119.12 | done v3.17.NEXT | fixture-tested (`test_ti_engine::ReassessTests`) |
| 16.15 | Automatically reassess relevant customers when | Evidence becomes stale | 119.12 | done v3.17.NEXT | fixture-tested (`test_ti_engine::ReassessTests`) |
| 16.16 | Automatically reassess relevant customers when | An integration disconnects | 119.12 | done v3.17.NEXT | fixture-tested (`test_ti_engine::ReassessTests`) |
| 16.17 | Automatically reassess relevant customers when | A remediation ticket is resolved | 119.12 | done v3.17.NEXT | fixture-tested (`test_ti_engine::ReassessTests`) |
| 16.18 | Automatically reassess relevant customers when | A technician records new verification evidence | 119.12 | done v3.17.NEXT | fixture-tested (`test_ti_engine::ReassessTests`) |
| 16.19 |  | Use incremental background processing. | 119.12 | done v3.17.NEXT | fixture-tested (`test_ti_engine::ReassessTests`) |
| 16.20 |  | Avoid performing full portfolio assessments during interactive page requests. | 119.12 | done v3.17.NEXT | fixture-tested (`test_ti_engine::ReassessTests`) |
| 16.21 |  | Also support scheduled reconciliation to detect missed events and stale observations. | 119.12 | done v3.17.NEXT | fixture-tested (`test_ti_engine::ReassessTests`) |

## 17. Intelligent Alerting And Escalation

| # | Group | Requirement | Id | Status | Note |
|---|---|---|---|---|---|
| 17.01 |  | Integrate with existing alerts, events, notifications, on-call scheduling and escalation functionality. | 119.17 | done v3.17.NEXT | events layer (new source threat_intel), notification bell, digests, outbound webhooks, on-call shifts and PSA maintenance windows reused; test_ti_workflows::AlertTests |
| 17.02 |  | Support configurable rules. | 119.17 | done v3.17.NEXT | test_ti_workflows::AlertTests |
| 17.03 | Examples | Known exploited vulnerability affecting an internet-facing customer service. | 119.17 | done v3.17.NEXT | test_ti_workflows::AlertTests |
| 17.04 | Examples | Critical vulnerability affecting multiple customers. | 119.17 | done v3.17.NEXT | test_ti_workflows::AlertTests |
| 17.05 | Examples | Security update missing after its remediation deadline. | 119.17 | done v3.17.NEXT | test_ti_workflows::AlertTests |
| 17.06 | Examples | Newly reported compromise of a customer vendor. | 119.17 | done v3.17.NEXT | test_ti_workflows::AlertTests |
| 17.07 | Examples | Affected asset with no assigned technician. | 119.17 | done v3.17.NEXT | test_ti_workflows::AlertTests |
| 17.08 | Examples | Critical inventory information unavailable. | 119.17 | done v3.17.NEXT | test_ti_workflows::AlertTests |
| 17.09 | Examples | Failed integration synchronization. | 119.17 | done v3.17.NEXT | test_ti_workflows::AlertTests |
| 17.10 | Examples | Threat intelligence source unavailable. | 119.17 | done v3.17.NEXT | test_ti_workflows::AlertTests |
| 17.11 |  | Support existing notification providers and expandable notification adapters. | 119.17 | done v3.17.NEXT | test_ti_workflows::AlertTests |
| 17.12 | Include | In-application notifications | 119.17 | done v3.17.NEXT | test_ti_workflows::AlertTests |
| 17.13 | Include | Email | 119.17 | done v3.17.NEXT | test_ti_workflows::AlertTests |
| 17.14 | Include | Microsoft Teams | 119.17 | done v3.17.NEXT | test_ti_workflows::AlertTests |
| 17.15 | Include | Slack | 119.17 | done v3.17.NEXT | test_ti_workflows::AlertTests |
| 17.16 | Include | Webhooks | 119.17 | done v3.17.NEXT | test_ti_workflows::AlertTests |
| 17.17 | Include | Other configured notification channels | 119.17 | partial v3.17.NEXT | Teams, Slack and signed generic webhook channels (IntelAlertChannel); no other channel kinds yet |
| 17.18 | Implement | Acknowledgement | 119.17 | done v3.17.NEXT | test_ti_workflows::AlertTests |
| 17.19 | Implement | Escalation | 119.17 | done v3.17.NEXT | test_ti_workflows::AlertTests |
| 17.20 | Implement | Deduplication | 119.17 | done v3.17.NEXT | test_ti_workflows::AlertTests |
| 17.21 | Implement | Cooldowns | 119.17 | done v3.17.NEXT | test_ti_workflows::AlertTests |
| 17.22 | Implement | Maintenance windows | 119.17 | done v3.17.NEXT | test_ti_workflows::AlertTests |
| 17.23 | Implement | Suppression rules | 119.17 | partial v3.17.NEXT | suppression through maintenance windows, minimum severity, deduplication and cooldowns; no separate suppression-rule list |
| 17.24 | Implement | Quiet hours | 119.17 | done v3.17.NEXT | test_ti_workflows::AlertTests |
| 17.25 | Implement | Emergency overrides | 119.17 | done v3.17.NEXT | test_ti_workflows::AlertTests |
| 17.26 | Implement | Notification history | 119.17 | done v3.17.NEXT | test_ti_workflows::AlertTests |
| 17.27 | Implement | Delivery failure monitoring | 119.17 | done v3.17.NEXT | test_ti_workflows::AlertTests |
| 17.28 |  | Prevent alert storms. | 119.17 | done v3.17.NEXT | test_ti_workflows::AlertTests |
| 17.29 |  | Do not automatically send external customer notifications unless explicitly configured and authorized. | 119.17 | done v3.17.NEXT | customer-facing outbound webhooks only for alerts of that customer, and only when a rule selects the webhook channel; alerts never e-mail customers |

## 18. Remediation Campaigns And Ticketing

| # | Group | Requirement | Id | Status | Note |
|---|---|---|---|---|---|
| 18.01 |  | Implement an MSP-wide remediation campaign system. | 119.18 | done v3.17.NEXT | test_ti_workflows::CampaignTests |
| 18.02 |  | A critical vulnerability affects 14 customers and 42 assets. | 119.18 | done v3.17.NEXT | test_ti_workflows::CampaignTests |
| 18.03 |  | A technician should be able to create a single remediation campaign and generate separate customer-specific tickets. | 119.18 | done v3.17.NEXT | test_ti_workflows::CampaignTests |
| 18.04 | Each campaign must support | Advisory association | 119.18 | done v3.17.NEXT | test_ti_workflows::CampaignTests |
| 18.05 | Each campaign must support | Affected customers | 119.18 | done v3.17.NEXT | test_ti_workflows::CampaignTests |
| 18.06 | Each campaign must support | Affected assets | 119.18 | done v3.17.NEXT | test_ti_workflows::CampaignTests |
| 18.07 | Each campaign must support | Assigned technicians | 119.18 | done v3.17.NEXT | test_ti_workflows::CampaignTests |
| 18.08 | Each campaign must support | Priority | 119.18 | done v3.17.NEXT | test_ti_workflows::CampaignTests |
| 18.09 | Each campaign must support | Deadlines | 119.18 | done v3.17.NEXT | test_ti_workflows::CampaignTests |
| 18.10 | Each campaign must support | Remediation instructions | 119.18 | done v3.17.NEXT | test_ti_workflows::CampaignTests |
| 18.11 | Each campaign must support | Verification checklists | 119.18 | done v3.17.NEXT | test_ti_workflows::CampaignTests |
| 18.12 | Each campaign must support | Customer communication drafts | 119.18 | done v3.17.NEXT | test_ti_workflows::CampaignTests |
| 18.13 | Each campaign must support | Progress tracking | 119.18 | done v3.17.NEXT | test_ti_workflows::CampaignTests |
| 18.14 | Each campaign must support | Exceptions | 119.18 | done v3.17.NEXT | test_ti_workflows::CampaignTests |
| 18.15 | Each campaign must support | Escalations | 119.18 | done v3.17.NEXT | test_ti_workflows::CampaignTests |
| 18.16 | Each campaign must support | Completion evidence | 119.18 | done v3.17.NEXT | test_ti_workflows::CampaignTests |
| 18.17 |  | Reuse existing PSA ticketing and project functionality. | 119.18 | partial v3.17.NEXT | tickets through the PSA ticket service (threat_exposure.remediation.new_ticket); PSA projects not used |
| 18.18 |  | Prevent duplicate tickets for the same active issue. | 119.18 | done v3.17.NEXT | test_ti_workflows::CampaignTests |
| 18.19 |  | Verify customer isolation throughout the existing vulnerability ticket creation process. | 119.18 | done v3.17.NEXT | AUDIT B1: assets.Vulnerability.create_remediation_ticket lists every customer's assets; fixed upstream (assets.Vulnerability.create_remediation_ticket per customer); test_ti_workflows::LegacyVulnerabilityTicketTests |
| 18.20 |  | Never include another customer's names, assets or evidence in a customer-specific ticket. | 119.18 | done v3.17.NEXT | existing assets.Vulnerability.create_remediation_ticket lists every customer's assets (AUDIT B1); test_ti_workflows::CampaignTests, test_ti_workflows::LegacyVulnerabilityTicketTests |
| 18.21 |  | Closing a ticket alone must not automatically confirm technical remediation. | 119.18 | done v3.17.NEXT | test_ti_workflows::CampaignTests |
| 18.22 |  | Require appropriate evidence for verified resolution. | 119.18 | done v3.17.NEXT | test_ti_workflows::CampaignTests |
| 18.23 | Track | First disclosure | 119.18 | done v3.17.NEXT | test_ti_workflows::CampaignTests |
| 18.24 | Track | First detection | 119.18 | done v3.17.NEXT | test_ti_workflows::CampaignTests |
| 18.25 | Track | First notification | 119.18 | done v3.17.NEXT | test_ti_workflows::CampaignTests |
| 18.26 | Track | Acknowledgement | 119.18 | done v3.17.NEXT | test_ti_workflows::CampaignTests |
| 18.27 | Track | Remediation started | 119.18 | done v3.17.NEXT | test_ti_workflows::CampaignTests |
| 18.28 | Track | Remediation completed | 119.18 | done v3.17.NEXT | test_ti_workflows::CampaignTests |
| 18.29 | Track | Verification completed | 119.18 | done v3.17.NEXT | test_ti_workflows::CampaignTests |
| 18.30 | Track | Total potential exposure duration | 119.18 | done v3.17.NEXT | test_ti_workflows::CampaignTests |
| 18.31 | Track | SLA performance | 119.18 | done v3.17.NEXT | test_ti_workflows::CampaignTests |

## 19. Documentation And Coverage Gaps

| # | Group | Requirement | Id | Status | Note |
|---|---|---|---|---|---|
| 19.01 |  | Automatically identify missing information that prevents accurate threat assessments. | 119.16 | done v3.17.NEXT | test_ti_workflows::GapDetectionTests |
| 19.02 | Examples | Firewall model documented without firmware version. | 119.16 | done v3.17.NEXT | test_ti_workflows::GapDetectionTests |
| 19.03 | Examples | Windows Server documented without OS build. | 119.16 | done v3.17.NEXT | test_ti_workflows::GapDetectionTests |
| 19.04 | Examples | IIS documented without patch information. | 119.16 | done v3.17.NEXT | test_ti_workflows::GapDetectionTests |
| 19.05 | Examples | Application documented without version. | 119.16 | done v3.17.NEXT | test_ti_workflows::GapDetectionTests |
| 19.06 | Examples | Unknown endpoint protection. | 119.16 | done v3.17.NEXT | test_ti_workflows::GapDetectionTests |
| 19.07 | Examples | Missing RMM device association. | 119.16 | done v3.17.NEXT | test_ti_workflows::GapDetectionTests |
| 19.08 | Examples | Missing customer-to-provider mapping. | 119.16 | done v3.17.NEXT | test_ti_workflows::GapDetectionTests |
| 19.09 | Examples | Stale inventory. | 119.16 | done v3.17.NEXT | test_ti_workflows::GapDetectionTests |
| 19.10 | Examples | Unverified external exposure. | 119.16 | done v3.17.NEXT | test_ti_workflows::GapDetectionTests |
| 19.11 | Examples | Conflicting security control information. | 119.16 | done v3.17.NEXT | test_ti_workflows::GapDetectionTests |
| 19.12 | Examples | Unknown backup software version. | 119.16 | done v3.17.NEXT | test_ti_workflows::GapDetectionTests |
| 19.13 | Examples | Missing responsible technician. | 119.16 | done v3.17.NEXT | test_ti_workflows::GapDetectionTests |
| 19.14 |  | Create a Documentation Gaps dashboard. | 119.16 | done v3.17.NEXT | test_ti_workflows::GapDetectionTests |
| 19.15 |  | Allow technicians to resolve gaps inline or create documentation tasks. | 119.16 | done v3.17.NEXT | test_ti_workflows::GapDetectionTests |
| 19.16 |  | Show the effect of missing information on threat assessment coverage and confidence. | 119.16 | done v3.17.NEXT | coverage state per customer (complete / reduced confidence / incomplete) on the gaps pages and reports; gaps.coverage() is exposed for the 119.11 scoring |
| 19.17 |  | A customer with incomplete information must not appear safer than a well-documented customer. | 119.16 | done v3.17.NEXT | customers with open coverage gaps are marked incomplete on the gaps pages, the MSP report and customer reports; scoring weight follows in 119.11 |

## 20. Optional Ai Threat Intelligence

| # | Group | Requirement | Id | Status | Note |
|---|---|---|---|---|---|
| 20.01 |  | Integrate with the existing clientst0r AI provider architecture. | 119.27 | done v3.17.NEXT | `threat_exposure/ai/intel_assists.py`; `test_ti_ops::AIAssistTests` (AI client mocked) |
| 20.02 |  | All AI functionality must be optional. | 119.27 | done v3.17.NEXT | `threat_exposure/ai/intel_assists.py`; `test_ti_ops::AIAssistTests` (AI client mocked) |
| 20.03 | Support | Threat summaries | 119.27 | done v3.17.NEXT | `threat_exposure/ai/intel_assists.py`; `test_ti_ops::AIAssistTests` (AI client mocked) |
| 20.04 | Support | Plain-English explanations | 119.27 | done v3.17.NEXT | `threat_exposure/ai/intel_assists.py`; `test_ti_ops::AIAssistTests` (AI client mocked) |
| 20.05 | Support | Technical explanations | 119.27 | done v3.17.NEXT | `threat_exposure/ai/intel_assists.py`; `test_ti_ops::AIAssistTests` (AI client mocked) |
| 20.06 | Support | Customer-specific impact summaries | 119.27 | done v3.17.NEXT | `threat_exposure/ai/intel_assists.py`; `test_ti_ops::AIAssistTests` (AI client mocked) |
| 20.07 | Support | Suggested product mappings | 119.27 | planned | not built in v3.17.NEXT (119.27 partial) |
| 20.08 | Support | Suggested advisory categorization | 119.27 | planned | not built in v3.17.NEXT (119.27 partial) |
| 20.09 | Support | Suggested remediation checklists | 119.27 | done v3.17.NEXT | `threat_exposure/ai/intel_assists.py`; `test_ti_ops::AIAssistTests` (AI client mocked) |
| 20.10 | Support | Suggested verification procedures | 119.27 | done v3.17.NEXT | `threat_exposure/ai/intel_assists.py`; `test_ti_ops::AIAssistTests` (AI client mocked) |
| 20.11 | Support | Missing information identification | 119.27 | done v3.17.NEXT | `threat_exposure/ai/intel_assists.py`; `test_ti_ops::AIAssistTests` (AI client mocked) |
| 20.12 | Support | Customer notification drafts | 119.27 | done v3.17.NEXT | `threat_exposure/ai/intel_assists.py`; `test_ti_ops::AIAssistTests` (AI client mocked) |
| 20.13 | Support | Executive summaries | 119.27 | planned | not built in v3.17.NEXT (119.27 partial) |
| 20.14 | Support | Weekly threat briefings | 119.27 | planned | not built in v3.17.NEXT (119.27 partial) |
| 20.15 | Support | Related advisory identification | 119.27 | planned | not built in v3.17.NEXT (119.27 partial) |
| 20.16 |  | Allow administrators to select configured AI providers. | 119.27 | done v3.17.NEXT | the customer AI policy's model profile (psa_ai profiles), as for every AI feature |
| 20.17 |  | Use existing AI permissions, privacy controls, redaction, customer isolation and usage tracking. | 119.27 | done v3.17.NEXT | `threat_exposure/ai/intel_assists.py`; `test_ti_ops::AIAssistTests` (AI client mocked) |
| 20.18 |  | Do not transmit private customer inventories or configuration information to external providers by default. | 119.27 | done v3.17.NEXT | `threat_exposure/ai/intel_assists.py`; `test_ti_ops::AIAssistTests` (AI client mocked) |
| 20.19 |  | Treat external advisory text, RSS articles, imported data and AI responses as untrusted content. | 119.27 | done v3.17.NEXT | `threat_exposure/ai/intel_assists.py`; `test_ti_ops::AIAssistTests` (AI client mocked) |
| 20.20 |  | Prevent prompt injection from influencing system actions. | 119.27 | done v3.17.NEXT | `threat_exposure/ai/intel_assists.py`; `test_ti_ops::AIAssistTests` (AI client mocked) |
| 20.21 |  | AI may suggest matches and recommendations. | 119.27 | done v3.17.NEXT | `threat_exposure/ai/intel_assists.py`; `test_ti_ops::AIAssistTests` (AI client mocked) |
| 20.22 |  | AI may not independently confirm vulnerabilities, close findings, execute changes or override authoritative evidence. | 119.27 | done v3.17.NEXT | `threat_exposure/ai/intel_assists.py`; `test_ti_ops::AIAssistTests` (AI client mocked) |
| 20.23 |  | Everything essential must continue working without AI. | 119.27 | done v3.17.NEXT | `threat_exposure/ai/intel_assists.py`; `test_ti_ops::AIAssistTests` (AI client mocked) |

## 21. Watchlists And Subscriptions

| # | Group | Requirement | Id | Status | Note |
|---|---|---|---|---|---|
| 21.01 | Allow administrators and authorized technicians to create… | Vendors | 119.19 | done v3.17.NEXT | `watchlists.py`, `views_ti` watchlist pages, `ti_briefings` runner; `threat_exposure/tests/test_ti_ui.py::WatchlistTests`, `BriefingTests` |
| 21.02 | Allow administrators and authorized technicians to create… | Products | 119.19 | done v3.17.NEXT | `watchlists.py`, `views_ti` watchlist pages, `ti_briefings` runner; `threat_exposure/tests/test_ti_ui.py::WatchlistTests`, `BriefingTests` |
| 21.03 | Allow administrators and authorized technicians to create… | Operating systems | 119.19 | done v3.17.NEXT | `watchlists.py`, `views_ti` watchlist pages, `ti_briefings` runner; `threat_exposure/tests/test_ti_ui.py::WatchlistTests`, `BriefingTests` |
| 21.04 | Allow administrators and authorized technicians to create… | Hardware models | 119.19 | done v3.17.NEXT | `watchlists.py`, `views_ti` watchlist pages, `ti_briefings` runner; `threat_exposure/tests/test_ti_ui.py::WatchlistTests`, `BriefingTests` |
| 21.05 | Allow administrators and authorized technicians to create… | CVE identifiers | 119.19 | done v3.17.NEXT | `watchlists.py`, `views_ti` watchlist pages, `ti_briefings` runner; `threat_exposure/tests/test_ti_ui.py::WatchlistTests`, `BriefingTests` |
| 21.06 | Allow administrators and authorized technicians to create… | Industries | 119.19 | done v3.17.NEXT | `watchlists.py`, `views_ti` watchlist pages, `ti_briefings` runner; `threat_exposure/tests/test_ti_ui.py::WatchlistTests`, `BriefingTests` |
| 21.07 | Allow administrators and authorized technicians to create… | Threat categories | 119.19 | done v3.17.NEXT | `watchlists.py`, `views_ti` watchlist pages, `ti_briefings` runner; `threat_exposure/tests/test_ti_ui.py::WatchlistTests`, `BriefingTests` |
| 21.08 | Allow administrators and authorized technicians to create… | Customer groups | 119.19 | done v3.17.NEXT | `watchlists.py`, `views_ti` watchlist pages, `ti_briefings` runner; `threat_exposure/tests/test_ti_ui.py::WatchlistTests`, `BriefingTests` |
| 21.09 | Allow administrators and authorized technicians to create… | Critical business services | 119.19 | done v3.17.NEXT | `watchlists.py`, `views_ti` watchlist pages, `ti_briefings` runner; `threat_exposure/tests/test_ti_ui.py::WatchlistTests`, `BriefingTests` |
| 21.10 | Allow administrators and authorized technicians to create… | Specific technology stacks | 119.19 | done v3.17.NEXT | `watchlists.py`, `views_ti` watchlist pages, `ti_briefings` runner; `threat_exposure/tests/test_ti_ui.py::WatchlistTests`, `BriefingTests` |
| 21.11 |  | Automatically create suggested watchlists based on the MSP's current customer inventory. | 119.19 | done v3.17.NEXT | `watchlists.py`, `views_ti` watchlist pages, `ti_briefings` runner; `threat_exposure/tests/test_ti_ui.py::WatchlistTests`, `BriefingTests` |
| 21.12 |  | Support notifications for watched products even when customer inventory is incomplete. | 119.19 | done v3.17.NEXT | `watchlists.py`, `views_ti` watchlist pages, `ti_briefings` runner; `threat_exposure/tests/test_ti_ui.py::WatchlistTests`, `BriefingTests` |
| 21.13 |  | Support daily, weekly and immediate threat briefings. | 119.19 | done v3.17.NEXT | `watchlists.py`, `views_ti` watchlist pages, `ti_briefings` runner; `threat_exposure/tests/test_ti_ui.py::WatchlistTests`, `BriefingTests` |

## 22. Reporting

| # | Group | Requirement | Id | Status | Note |
|---|---|---|---|---|---|
| 22.01 | Create professional reports for | MSP-wide threat intelligence | 119.28 | done v3.17.NEXT | test_ti_workflows::ReportTests |
| 22.02 | Create professional reports for | Customer-specific threat intelligence | 119.28 | done v3.17.NEXT | test_ti_workflows::ReportTests |
| 22.03 | Create professional reports for | Known exploited vulnerabilities | 119.28 | done v3.17.NEXT | test_ti_workflows::ReportTests |
| 22.04 | Create professional reports for | Internet-facing exposure | 119.28 | done v3.17.NEXT | test_ti_workflows::ReportTests |
| 22.05 | Create professional reports for | Outstanding critical patches | 119.28 | done v3.17.NEXT | test_ti_workflows::ReportTests |
| 22.06 | Create professional reports for | Remediation campaigns | 119.28 | done v3.17.NEXT | test_ti_workflows::ReportTests |
| 22.07 | Create professional reports for | Vulnerability aging | 119.28 | done v3.17.NEXT | test_ti_workflows::ReportTests |
| 22.08 | Create professional reports for | SLA performance | 119.28 | done v3.17.NEXT | test_ti_workflows::ReportTests |
| 22.09 | Create professional reports for | Historical exposure | 119.28 | done v3.17.NEXT | test_ti_workflows::ReportTests |
| 22.10 | Create professional reports for | Vendor risk | 119.28 | done v3.17.NEXT | test_ti_workflows::ReportTests |
| 22.11 | Create professional reports for | Inventory completeness | 119.28 | done v3.17.NEXT | test_ti_workflows::ReportTests |
| 22.12 | Create professional reports for | Integration coverage | 119.28 | done v3.17.NEXT | integration coverage table (sources, stale and disconnected writers) in the internal report |
| 22.13 | Create professional reports for | Documentation gaps | 119.28 | done v3.17.NEXT | test_ti_workflows::ReportTests |
| 22.14 | Create professional reports for | Risk improvement | 119.28 | done v3.17.NEXT | before-and-after history section (new versus closed over 90 days) |
| 22.15 |  | Integrate into existing customer reports and quarterly business reviews. | 119.28 | done v3.17.NEXT | test_ti_workflows::ReportTests |
| 22.16 |  | Include charts, trends, remediation timelines and before-and-after comparisons. | 119.28 | partial v3.17.NEXT | ageing distribution bars and remediation timelines on pages, before-and-after section; PDF reports carry tables only (no chart images) |
| 22.17 |  | Provide appropriate PDF, CSV and spreadsheet exports. | 119.28 | done v3.17.NEXT | PDF through the report builder, CSV and spreadsheet exports audited (audit.guard.audited_export); test_ti_workflows::PageTests |
| 22.18 |  | Separate technical reports from customer-facing executive reports. | 119.28 | done v3.17.NEXT | test_ti_workflows::ReportTests |
| 22.19 |  | Never expose another customer's information or restricted internal technical evidence. | 119.28 | done v3.17.NEXT | customer audience drops inventory labels and evidence; exports scoped to export and view permissions; test_ti_workflows::ReportTests, test_ti_workflows::PageTests |

## 23. Administration And Permissions

| # | Group | Requirement | Id | Status | Note |
|---|---|---|---|---|---|
| 23.01 |  | Make the feature configurable through Settings. | 119.2 | partial v3.17.NEXT — switches grouped on Settings → Threat & Exposure; source, adapter and connector pages come with 119.4 / 119.6 / 119.21 |  |
| 23.02 | Provide independent switches for | Threat intelligence module | 119.2 | done v3.17.NEXT | 118.25 `threat_intel_enabled` is the module switch; every Phase 119 switch needs it (`test_ti_foundation::SwitchTests`) |
| 23.03 | Provide independent switches for | Vulnerability feeds | 119.2 | done v3.17.NEXT | `ThreatExposureSettings` switch, off by default, effective only with the module and "Threat intelligence" (`access.intel_feature_enabled`); `test_ti_foundation::SwitchTests` |
| 23.04 | Provide independent switches for | Security newsfeeds | 119.2 | done v3.17.NEXT | `ThreatExposureSettings` switch, off by default, effective only with the module and "Threat intelligence" (`access.intel_feature_enabled`); `test_ti_foundation::SwitchTests` |
| 23.05 | Provide independent switches for | Individual intelligence providers | 119.2 | partial v3.17.NEXT — `IntelSource.enabled` (default off) exists; enforced by the 119.6 registry |  |
| 23.06 | Provide independent switches for | Individual integration adapters | 119.2 | partial v3.17.NEXT — `AdapterSetting.enabled` and `ConnectorDefinition.enabled` exist; enforced by 119.4 / 119.21 |  |
| 23.07 | Provide independent switches for | Customer impact assessment | 119.2 | done v3.17.NEXT | `ThreatExposureSettings` switch, off by default, effective only with the module and "Threat intelligence" (`access.intel_feature_enabled`); `test_ti_foundation::SwitchTests` |
| 23.08 | Provide independent switches for | Automatic reassessment | 119.2 | done v3.17.NEXT | `ThreatExposureSettings` switch, off by default, effective only with the module and "Threat intelligence" (`access.intel_feature_enabled`); `test_ti_foundation::SwitchTests` |
| 23.09 | Provide independent switches for | Risk score contribution | 119.2 | partial v3.17.NEXT — `intel_score_contribution_enabled` exists (off); 118.25 matches still reach the engine regardless until 119.11 reads it (a methodology change) |  |
| 23.10 | Provide independent switches for | Automatic ticket generation | 119.2 | done v3.17.NEXT | `ThreatExposureSettings` switch, off by default, effective only with the module and "Threat intelligence" (`access.intel_feature_enabled`); `test_ti_foundation::SwitchTests` |
| 23.11 | Provide independent switches for | Remediation campaigns | 119.2 | done v3.17.NEXT | `ThreatExposureSettings` switch, off by default, effective only with the module and "Threat intelligence" (`access.intel_feature_enabled`); `test_ti_foundation::SwitchTests` |
| 23.12 | Provide independent switches for | Emergency notifications | 119.2 | done v3.17.NEXT | `ThreatExposureSettings` switch, off by default, effective only with the module and "Threat intelligence" (`access.intel_feature_enabled`); `test_ti_foundation::SwitchTests` |
| 23.13 | Provide independent switches for | AI processing | 119.2 | done v3.17.NEXT | `ThreatExposureSettings` switch, off by default, effective only with the module and "Threat intelligence" (`access.intel_feature_enabled`); `test_ti_foundation::SwitchTests` |
| 23.14 | Provide independent switches for | Customer-facing reports | 119.2 | done v3.17.NEXT | `ThreatExposureSettings` switch, off by default, effective only with the module and "Threat intelligence" (`access.intel_feature_enabled`); `test_ti_foundation::SwitchTests` |
| 23.15 | Provide independent switches for | Customer portal visibility | 119.2 | done v3.17.NEXT | `ThreatExposureSettings` switch, off by default, effective only with the module and "Threat intelligence" (`access.intel_feature_enabled`); `test_ti_foundation::SwitchTests` |
| 23.16 |  | Follow the existing module enable/disable architecture. | 119.2 | done v3.17.NEXT | module switch + `FEATURE_SWITCHES` + per-row enable, no new module switch |
| 23.17 |  | Disabling functionality must stop associated jobs and hide unavailable UI without deleting historical data. | 119.2 | partial v3.17.NEXT — every Phase 119 task is idle with the reason while its switch is off and no data is deleted (`test_ti_foundation::SchedulerTests`); hiding each page is tested by the id that adds it |  |
| 23.18 | Implement granular permissions for | View intelligence | 119.2 | done v3.17.NEXT | 8 new keys (accounts 0081) or the reused Phase 118 key, PROGRAM section 6; `test_ti_foundation::PermissionTests` |
| 23.19 | Implement granular permissions for | View customer impact | 119.2 | done v3.17.NEXT | 8 new keys (accounts 0081) or the reused Phase 118 key, PROGRAM section 6; `test_ti_foundation::PermissionTests` |
| 23.20 | Implement granular permissions for | View restricted technical evidence | 119.2 | done v3.17.NEXT | 8 new keys (accounts 0081) or the reused Phase 118 key, PROGRAM section 6; `test_ti_foundation::PermissionTests` |
| 23.21 | Implement granular permissions for | Manage intelligence sources | 119.2 | done v3.17.NEXT | 8 new keys (accounts 0081) or the reused Phase 118 key, PROGRAM section 6; `test_ti_foundation::PermissionTests` |
| 23.22 | Implement granular permissions for | Manage integrations | 119.2 | done v3.17.NEXT | 8 new keys (accounts 0081) or the reused Phase 118 key, PROGRAM section 6; `test_ti_foundation::PermissionTests` |
| 23.23 | Implement granular permissions for | Manage product mappings | 119.2 | done v3.17.NEXT | 8 new keys (accounts 0081) or the reused Phase 118 key, PROGRAM section 6; `test_ti_foundation::PermissionTests` |
| 23.24 | Implement granular permissions for | Manage watchlists | 119.2 | done v3.17.NEXT | 8 new keys (accounts 0081) or the reused Phase 118 key, PROGRAM section 6; `test_ti_foundation::PermissionTests` |
| 23.25 | Implement granular permissions for | Confirm applicability | 119.2 | done v3.17.NEXT | 8 new keys (accounts 0081) or the reused Phase 118 key, PROGRAM section 6; `test_ti_foundation::PermissionTests` |
| 23.26 | Implement granular permissions for | Mark not affected | 119.2 | done v3.17.NEXT | 8 new keys (accounts 0081) or the reused Phase 118 key, PROGRAM section 6; `test_ti_foundation::PermissionTests` |
| 23.27 | Implement granular permissions for | Verify remediation | 119.2 | done v3.17.NEXT | 8 new keys (accounts 0081) or the reused Phase 118 key, PROGRAM section 6; `test_ti_foundation::PermissionTests` |
| 23.28 | Implement granular permissions for | Create tickets | 119.2 | done v3.17.NEXT | 8 new keys (accounts 0081) or the reused Phase 118 key, PROGRAM section 6; `test_ti_foundation::PermissionTests` |
| 23.29 | Implement granular permissions for | Create campaigns | 119.2 | done v3.17.NEXT | 8 new keys (accounts 0081) or the reused Phase 118 key, PROGRAM section 6; `test_ti_foundation::PermissionTests` |
| 23.30 | Implement granular permissions for | Manage exceptions | 119.2 | done v3.17.NEXT | 8 new keys (accounts 0081) or the reused Phase 118 key, PROGRAM section 6; `test_ti_foundation::PermissionTests` |
| 23.31 | Implement granular permissions for | Configure alerts | 119.2 | done v3.17.NEXT | 8 new keys (accounts 0081) or the reused Phase 118 key, PROGRAM section 6; `test_ti_foundation::PermissionTests` |
| 23.32 | Implement granular permissions for | Run synchronization | 119.2 | done v3.17.NEXT | 8 new keys (accounts 0081) or the reused Phase 118 key, PROGRAM section 6; `test_ti_foundation::PermissionTests` |
| 23.33 | Implement granular permissions for | Generate reports | 119.2 | done v3.17.NEXT | 8 new keys (accounts 0081) or the reused Phase 118 key, PROGRAM section 6; `test_ti_foundation::PermissionTests` |
| 23.34 | Implement granular permissions for | Export information | 119.2 | done v3.17.NEXT | 8 new keys (accounts 0081) or the reused Phase 118 key, PROGRAM section 6; `test_ti_foundation::PermissionTests` |
| 23.35 | Implement granular permissions for | Use AI | 119.2 | done v3.17.NEXT | 8 new keys (accounts 0081) or the reused Phase 118 key, PROGRAM section 6; `test_ti_foundation::PermissionTests` |
| 23.36 | Implement granular permissions for | Manage module settings | 119.2 | done v3.17.NEXT | 8 new keys (accounts 0081) or the reused Phase 118 key, PROGRAM section 6; `test_ti_foundation::PermissionTests` |
| 23.37 |  | Enforce permissions server-side. | 119.2 | partial v3.17.NEXT — `access.require_intel_perm` and `access.org_ids` scoping provided; every UI/API id tests it |  |
| 23.38 |  | Respect existing customer access restrictions and integration-specific visibility rules. | 119.2 | partial v3.17.NEXT — `access.require_intel_perm` and `access.org_ids` scoping provided; every UI/API id tests it |  |
| 23.39 |  | Do not leak customer counts, names or asset information through aggregate dashboards, searches, APIs, exports, notifications or UI elements. | 119.2 | partial v3.17.NEXT — `access.require_intel_perm` and `access.org_ids` scoping provided; every UI/API id tests it |  |

## 24. Performance And Reliability

| # | Group | Requirement | Id | Status | Note |
|---|---|---|---|---|---|
| 24.01 |  | Design this for small MSPs through large MSPs with thousands of customers and hundreds of thousands of assets. | 119.29 | partial v3.17.NEXT | flat query counts verified at 3000 inventory items (`test_ti_ops::LargeInventoryPerformanceTests`); hundreds of thousands of assets not measured |
| 24.02 | Use | Indexed normalized product identifiers | 119.29 | done v3.17.NEXT | product-id indexes from 119.2 exercised by `test_ti_ops::LargeInventoryPerformanceTests` |
| 24.03 | Use | Incremental intelligence updates | 119.29 | done v3.17.NEXT | checkpointed incremental feeds (119.6 / 119.9) and the incremental inventory run (119.5) |
| 24.04 | Use | Background workers | 119.29 | done v3.17.NEXT | scheduler tasks only (`jobs.TI_TASKS`); pages read stored rows |
| 24.05 | Use | Batched correlation | 119.29 | done v3.17.NEXT | per-customer correlation with a flat query count (`test_ti_ops::LargeInventoryPerformanceTests`) |
| 24.06 | Use | Cached dashboard results | 119.29 | planned | not cached yet: pages read pre-computed rows with fixed query counts; a result cache is outstanding |
| 24.07 | Use | Efficient database queries | 119.29 | done v3.17.NEXT | fixed query counts: `core/tests/test_page_budgets.py::ThreatIntelHealthBudgetTests` and the TI page budget tests |
| 24.08 | Use | Idempotent processing | 119.29 | done v3.17.NEXT | idempotent ingest, correlation and retention (`test_ti_ops::RetentionTests`, `MixedVendorAcceptanceTests`) |
| 24.09 | Use | Deduplication | 119.29 | done v3.17.NEXT | one threat per CVE, one ticket per customer and threat (119.9 / 119.18) |
| 24.10 | Use | Configurable concurrency | 119.29 | planned | one scheduler worker per task; configurable concurrency not built |
| 24.11 | Use | API rate limiting | 119.4 | done v3.17.NEXT | per-host token bucket in `core.safe_http`, per-source rate limit |
| 24.12 | Use | Retry with exponential backoff | 119.4 | done v3.17.NEXT | retry pattern of `providers/base._create_session` in `download_to_file` |
| 24.13 | Use | Checkpointed imports | 119.4 | done v3.17.NEXT | `runner.run_source` checkpoint before / after; failed run never advances it |
| 24.14 | Use | Scheduled reconciliation | 119.29 | done v3.17.NEXT | `ti_reconcile` (119.12) |
| 24.15 | Use | Configurable retention | 119.29 | done v3.17.NEXT | `ti_retention` with four configurable periods (`test_ti_ops::RetentionTests`) |
| 24.16 | Use | Source-specific synchronization schedules | 119.4 | done v3.17.NEXT | per-source poll interval and failure backoff (`runner.due`) |
| 24.17 |  | Do not download the entire vulnerability database for every customer. | 119.10 | planned |  |
| 24.18 |  | Maintain shared public intelligence records and isolated customer-specific matching evidence. | 119.10 | planned |  |
| 24.19 |  | Download intelligence locally and perform customer matching locally wherever possible. | 119.10 | planned |  |
| 24.20 |  | Avoid sending customer inventories to public intelligence providers. | 119.10 | planned |  |
| 24.21 | Include an intelligence health dashboard showing | Last successful update | 119.29 | done v3.17.NEXT | intelligence health page (`threat_exposure/ti_health.py`; `test_ti_ops::HealthPageTests`) |
| 24.22 | Include an intelligence health dashboard showing | Last attempted update | 119.29 | done v3.17.NEXT | intelligence health page (`threat_exposure/ti_health.py`; `test_ti_ops::HealthPageTests`) |
| 24.23 | Include an intelligence health dashboard showing | Records imported | 119.29 | done v3.17.NEXT | intelligence health page (`threat_exposure/ti_health.py`; `test_ti_ops::HealthPageTests`) |
| 24.24 | Include an intelligence health dashboard showing | Records updated | 119.29 | done v3.17.NEXT | intelligence health page (`threat_exposure/ti_health.py`; `test_ti_ops::HealthPageTests`) |
| 24.25 | Include an intelligence health dashboard showing | Failed records | 119.29 | done v3.17.NEXT | intelligence health page (`threat_exposure/ti_health.py`; `test_ti_ops::HealthPageTests`) |
| 24.26 | Include an intelligence health dashboard showing | API errors | 119.29 | done v3.17.NEXT | intelligence health page (`threat_exposure/ti_health.py`; `test_ti_ops::HealthPageTests`) |
| 24.27 | Include an intelligence health dashboard showing | Rate limit status | 119.29 | done v3.17.NEXT | intelligence health page (`threat_exposure/ti_health.py`; `test_ti_ops::HealthPageTests`) |
| 24.28 | Include an intelligence health dashboard showing | Stale sources | 119.29 | done v3.17.NEXT | intelligence health page (`threat_exposure/ti_health.py`; `test_ti_ops::HealthPageTests`) |
| 24.29 | Include an intelligence health dashboard showing | Processing backlog | 119.29 | done v3.17.NEXT | intelligence health page (`threat_exposure/ti_health.py`; `test_ti_ops::HealthPageTests`) |
| 24.30 | Include an intelligence health dashboard showing | Integration failures | 119.29 | done v3.17.NEXT | intelligence health page (`threat_exposure/ti_health.py`; `test_ti_ops::HealthPageTests`) |
| 24.31 | Include an intelligence health dashboard showing | Unmatched product count | 119.29 | done v3.17.NEXT | intelligence health page (`threat_exposure/ti_health.py`; `test_ti_ops::HealthPageTests`) |
| 24.32 |  | A failed source must never silently imply a secure customer environment. | 119.29 | done v3.17.NEXT | intelligence health page (`threat_exposure/ti_health.py`; `test_ti_ops::HealthPageTests`) |

## 25. Security And Privacy

| # | Group | Requirement | Id | Status | Note |
|---|---|---|---|---|---|
| 25.01 |  | Apply the existing security architecture and best practices. | 119.2 | planned |  |
| 25.02 | Include | Encrypted credentials | 119.4 | done v3.17.NEXT | `IntelSource.credential` (encrypted), write-only form field |
| 25.03 | Include | Least-privilege integration access | 119.4 | partial v3.17.NEXT | GET-only connectors, install-wide management permission; vendor least-privilege guidance with each connector |
| 25.04 | Include | Strict tenant isolation | 119.2 | partial v3.17.NEXT — customer evidence tables inherit `CustomerScoped`, shared intelligence has no customer (`test_ti_foundation::InventoryAndIsolationTests`); each UI/API id adds its own isolation test |  |
| 25.05 | Include | Credential redaction | 119.4 | done v3.17.NEXT | `http.redact` on every error and log line; audit records "[replaced]" only |
| 25.06 | Include | Safe URL validation | 119.4 | done v3.17.NEXT | `validate_url` per hop, custom source URLs validated on save |
| 25.07 | Include | SSRF protection | 119.4 | done v3.17.NEXT | connect-time IP pinning, redirects re-checked, private hosts only by `IntelHostAllowance`, metadata always refused |
| 25.08 | Include | Secure webhook authentication | 119.21 | done v3.17.NEXT | connectors/webhook.py (HMAC-SHA256, constant-time compare, required timestamp) |
| 25.09 | Include | Replay protection where supported | 119.21 | done v3.17.NEXT | api_access.webhook_guard claim (timestamp window + digest), duplicates acknowledged, not processed |
| 25.10 | Include | Import validation | 119.20 | planned |  |
| 25.11 | Include | File size limits | 119.20 | planned |  |
| 25.12 | Include | Safe XML parsing | 119.20 | planned |  |
| 25.13 | Include | HTML sanitization | 119.8 | done v3.17.NEXT | intel/sanitize.py: rebuilt from tokens, allowlist tags, http(s) links only with rel=noopener, scripts / styles / frames / SVG removed with content, images removed (no tracking pixels), text mode for stored summaries (`test_ti_news::SanitizeTests`) |
| 25.10 | Include | Import validation | 119.20 | done v3.17.NEXT | `connectors/mapping.validate` and per-row validation (119.20) |
| 25.11 | Include | File size limits | 119.20 | done v3.17.NEXT | 10 MB, 20 000 records, 200 columns, 4 000 characters per value (`connectors/files.py`) |
| 25.12 | Include | Safe XML parsing | 119.20 | done v3.17.NEXT | defusedxml with forbid_dtd / forbid_entities / forbid_external for XML imports (119.20) |
| 25.13 | Include | HTML sanitization | 119.8 | planned |  |
| 25.14 | Include | Secure outbound requests | 119.4 | done v3.17.NEXT | generic User-Agent `Clientst0r/<version>`, credentials in headers, dropped on cross-host redirects |
| 25.15 | Include | Audit logging | 119.2 | planned |  |
| 25.16 | Include | Data retention controls | 119.29 | done v3.17.NEXT | retention periods in module settings; customer evidence never pruned (`test_ti_ops::RetentionTests`) |
| 25.17 | Include | Secrets excluded from logs | 119.4 | done v3.17.NEXT | credentials never logged (`test_ti_sources::HttpClientTests`) |
| 25.18 | Include | Protection against malicious feed content | 119.8 | done v3.17.NEXT | defusedxml (no DTD, entities or external references), body and item caps, wrong shapes fail the run visibly and keep the last good data, URLs re-validated in the store, STIX strings sanitized and truncated (`test_ti_news::NewsParseTests`, `NewsStoreTests`, `TaxiiTests`) |
| 25.19 | Include | Protection against spreadsheet formula injection | 119.20 | planned | core/csv_safe; XLSX exports need a safe writer (AUDIT G12, 119.28); dashboard CSV bug B3 |
| 25.18 | Include | Protection against malicious feed content | 119.8 | planned |  |
| 25.19 | Include | Protection against spreadsheet formula injection | 119.20 | partial v3.17.NEXT | import error report through core/csv_safe (119.20); core/csv_safe; XLSX exports need a safe writer (AUDIT G12, 119.28); dashboard CSV bug B3 |
| 25.20 |  | Do not introduce external telemetry or mandatory cloud dependencies. | 119.2 | planned |  |
| 25.21 |  | Use authorized, read-only information sources. | 119.2 | planned |  |

## 26. User Interface Requirements

| # | Group | Requirement | Id | Status | Note |
|---|---|---|---|---|---|
| 26.01 |  | The interface needs to look professional and polished. | 119.13 | partial v3.17.NEXT — built on the design tokens and the dashboard patterns; not yet reviewed by hand in a browser |  |
| 26.02 |  | Target a 9/10 or 10/10 enterprise MSP security dashboard. | 119.13 | partial v3.17.NEXT — not yet reviewed by hand in a browser |  |
| 26.03 |  | Follow the existing clientst0r design system. | 119.13 | done v3.17.NEXT | `templates/threat_exposure/ti/`; `threat_exposure/tests/test_ti_ui.py::TIPageBudgetTests` |
| 26.04 | Requirements | Excellent dark mode | 119.13 | partial v3.17.NEXT — semantic tokens only; not yet checked by hand in dark mode |  |
| 26.05 | Requirements | Excellent light mode | 119.13 | partial v3.17.NEXT — semantic tokens only; not yet checked by hand in light mode |  |
| 26.06 | Requirements | Compact desktop layout | 119.13 | done v3.17.NEXT | `templates/threat_exposure/ti/`; `threat_exposure/tests/test_ti_ui.py::TIPageBudgetTests` |
| 26.07 | Requirements | Responsive mobile layout | 119.13 | partial v3.17.NEXT — responsive grid; not yet checked on a phone |  |
| 26.08 | Requirements | Consistent typography | 119.13 | done v3.17.NEXT | `templates/threat_exposure/ti/`; `threat_exposure/tests/test_ti_ui.py::TIPageBudgetTests` |
| 26.09 | Requirements | Useful charts | 119.13 | done v3.17.NEXT | `templates/threat_exposure/ti/`; `threat_exposure/tests/test_ti_ui.py::TIPageBudgetTests` |
| 26.10 | Requirements | Clear risk indicators | 119.13 | done v3.17.NEXT | `templates/threat_exposure/ti/`; `threat_exposure/tests/test_ti_ui.py::TIPageBudgetTests` |
| 26.11 | Requirements | Clickable KPI cards | 119.13 | done v3.17.NEXT | `templates/threat_exposure/ti/`; `threat_exposure/tests/test_ti_ui.py::TIPageBudgetTests` |
| 26.12 | Requirements | Expandable evidence | 119.13 | done v3.17.NEXT | `templates/threat_exposure/ti/`; `threat_exposure/tests/test_ti_ui.py::TIPageBudgetTests` |
| 26.13 | Requirements | Clear confidence indicators | 119.13 | done v3.17.NEXT | `templates/threat_exposure/ti/`; `threat_exposure/tests/test_ti_ui.py::TIPageBudgetTests` |
| 26.14 | Requirements | Accessible status labels | 119.13 | done v3.17.NEXT | `templates/threat_exposure/ti/`; `threat_exposure/tests/test_ti_ui.py::TIPageBudgetTests` |
| 26.15 | Requirements | Compact actionable tables | 119.13 | done v3.17.NEXT | `templates/threat_exposure/ti/`; `threat_exposure/tests/test_ti_ui.py::TIPageBudgetTests` |
| 26.16 | Requirements | Minimal unnecessary whitespace | 119.13 | done v3.17.NEXT | `templates/threat_exposure/ti/`; `threat_exposure/tests/test_ti_ui.py::TIPageBudgetTests` |
| 26.17 | Requirements | No excessive vertical scrolling for main summaries | 119.13 | done v3.17.NEXT | `templates/threat_exposure/ti/`; `threat_exposure/tests/test_ti_ui.py::TIPageBudgetTests` |
| 26.18 | Requirements | No unnecessary oversized cards | 119.13 | done v3.17.NEXT | `templates/threat_exposure/ti/`; `threat_exposure/tests/test_ti_ui.py::TIPageBudgetTests` |
| 26.19 | Requirements | No cluttered or gimmicky AI-generated appearance | 119.13 | done v3.17.NEXT | `templates/threat_exposure/ti/`; `threat_exposure/tests/test_ti_ui.py::TIPageBudgetTests` |
| 26.20 |  | Make common technician actions available in one or two clicks wherever practical. | 119.13 | done v3.17.NEXT | `templates/threat_exposure/ti/`; `threat_exposure/tests/test_ti_ui.py::TIPageBudgetTests` |
| 26.21 | Prioritize answering | 1. What just happened? | 119.13 | done v3.17.NEXT | answered on overview and advisory detail (119.13/119.14) and C360 (119.15); `templates/threat_exposure/ti/`; `threat_exposure/tests/test_ti_ui.py::TIPageBudgetTests` |
| 26.22 | Prioritize answering | 2. Which customers could be affected? | 119.13 | done v3.17.NEXT | answered on overview and advisory detail (119.13/119.14) and C360 (119.15); `templates/threat_exposure/ti/`; `threat_exposure/tests/test_ti_ui.py::TIPageBudgetTests` |
| 26.23 | Prioritize answering | 3. Why were they flagged? | 119.13 | done v3.17.NEXT | answered on overview and advisory detail (119.13/119.14) and C360 (119.15); `templates/threat_exposure/ti/`; `threat_exposure/tests/test_ti_ui.py::TIPageBudgetTests` |
| 26.24 | Prioritize answering | 4. How confident are we? | 119.13 | done v3.17.NEXT | answered on overview and advisory detail (119.13/119.14) and C360 (119.15); `templates/threat_exposure/ti/`; `threat_exposure/tests/test_ti_ui.py::TIPageBudgetTests` |
| 26.25 | Prioritize answering | 5. What protects them? | 119.13 | done v3.17.NEXT | answered on overview and advisory detail (119.13/119.14) and C360 (119.15); `templates/threat_exposure/ti/`; `threat_exposure/tests/test_ti_ui.py::TIPageBudgetTests` |
| 26.26 | Prioritize answering | 6. What information is missing? | 119.13 | done v3.17.NEXT | answered on overview and advisory detail (119.13/119.14) and C360 (119.15); `templates/threat_exposure/ti/`; `threat_exposure/tests/test_ti_ui.py::TIPageBudgetTests` |
| 26.27 | Prioritize answering | 7. What do we need to do? | 119.13 | done v3.17.NEXT | answered on overview and advisory detail (119.13/119.14) and C360 (119.15); `templates/threat_exposure/ti/`; `threat_exposure/tests/test_ti_ui.py::TIPageBudgetTests` |
| 26.28 | Prioritize answering | 8. Who is responsible? | 119.13 | done v3.17.NEXT | answered on overview and advisory detail (119.13/119.14) and C360 (119.15); `templates/threat_exposure/ti/`; `threat_exposure/tests/test_ti_ui.py::TIPageBudgetTests` |
| 26.29 | Prioritize answering | 9. Has remediation been verified? | 119.13 | done v3.17.NEXT | answered on overview and advisory detail (119.13/119.14) and C360 (119.15); `templates/threat_exposure/ti/`; `threat_exposure/tests/test_ti_ui.py::TIPageBudgetTests` |

## 27. Testing And Acceptance Criteria

| # | Group | Requirement | Id | Status | Note |
|---|---|---|---|---|---|
| 27.01 |  | Create automated tests and realistic synthetic demonstration data. | 119.30 | done v3.17.NEXT | `seed_threat_intel_demo` (threat_exposure/demo_intel.py) and the fixture tests |
| 27.02 | Test at minimum | Customer with no integrations. | 119.5 | done v3.17.NEXT | test_customer_with_no_integrations_uses_documentation (fixture data) |
| 27.03 | Test at minimum | Customer with manual documentation only. | 119.5 | done v3.17.NEXT | ManualTests + documentation writers (fixture data) |
| 27.04 | Test at minimum | Customer with NinjaOne and Fortinet. | 119.25 | planned | fixture data; firewall half from 119.25, RMM half from 119.5 |
| 27.05 | Test at minimum | Customer with Datto RMM and SonicWall. | 119.25 | planned | fixture data; firewall half from 119.25, RMM half from 119.5 |
| 27.06 | Test at minimum | Customer with rem0te and OPNMGR data. | 119.26 | planned | OPNMGR half blocked on Connect contract |
| 27.07 | Test at minimum | Customer using generic imported inventory. | 119.5 | done v3.17.NEXT | test_customer_with_imported_inventory_is_a_first_class_source (writer path; 119.20 builds the import) (fixture data) |
| 27.08 | Test at minimum | Multiple RMM providers for one customer. | 119.5 | done v3.17.NEXT | test_multiple_providers_one_customer_consolidate_and_conflict (fixture data) |
| 27.09 | Test at minimum | Different providers across customers. | 119.5 | done v3.17.NEXT | test_different_providers_across_customers_never_merge (fixture data) |
| 27.10 | Test at minimum | Duplicate devices reported by multiple providers. | 119.5 | done v3.17.NEXT | test_multiple_providers_one_customer_consolidate_and_conflict (fixture data) |
| 27.11 | Test at minimum | Conflicting software versions. | 119.5 | done v3.17.NEXT | test_multiple_providers_one_customer_consolidate_and_conflict (fixture data) |
| 27.12 | Test at minimum | Missing firmware information. | 119.5 | done v3.17.NEXT | test_missing_firmware_and_patch_information_are_gaps (fixture data) |
| 27.13 | Test at minimum | Missing patch information. | 119.5 | done v3.17.NEXT | test_missing_firmware_and_patch_information_are_gaps (fixture data) |
| 27.14 | Test at minimum | Stale RMM data. | 119.5 | done v3.17.NEXT | test_stale_rmm_data_is_stale_never_current (fixture data) |
| 27.15 | Test at minimum | Disconnected firewall management. | 119.5 | done v3.17.NEXT | test_network_controller_and_disconnected_firewall_management (fixture data) |
| 27.16 | Test at minimum | Failed intelligence feeds. | 119.6 | planned |  |
| 27.07 | Test at minimum | Customer using generic imported inventory. | 119.5 | planned |  |
| 27.08 | Test at minimum | Multiple RMM providers for one customer. | 119.5 | planned |  |
| 27.09 | Test at minimum | Different providers across customers. | 119.5 | planned |  |
| 27.10 | Test at minimum | Duplicate devices reported by multiple providers. | 119.5 | planned |  |
| 27.11 | Test at minimum | Conflicting software versions. | 119.5 | planned |  |
| 27.12 | Test at minimum | Missing firmware information. | 119.5 | planned |  |
| 27.13 | Test at minimum | Missing patch information. | 119.5 | planned |  |
| 27.14 | Test at minimum | Stale RMM data. | 119.5 | planned |  |
| 27.15 | Test at minimum | Disconnected firewall management. | 119.5 | planned |  |
| 27.16 | Test at minimum | Failed intelligence feeds. | 119.6 | done v3.17.NEXT | fixture-tested: invalid feed, rate limit, store failure keep the checkpoint and show the failure (`test_ti_core_feeds::KevFeedTests`, `NvdFeedTests`, `FeedJobTests`) |
| 27.17 | Test at minimum | Duplicate CVE advisories. | 119.9 | done v3.17.NEXT | fixture-tested; `test_ti_advisory_processing::IdempotencyTests`, `MultiCveTests`, `CveAssignmentTests` |
| 27.18 | Test at minimum | Revised advisories. | 119.9 | done v3.17.NEXT | fixture-tested; `test_ti_advisory_processing::RevisionTests` |
| 27.19 | Test at minimum | Withdrawn vulnerabilities. | 119.9 | done v3.17.NEXT | fixture-tested; `test_ti_advisory_processing::RejectionTests` |
| 27.20 | Test at minimum | Known exploited vulnerability. | 119.10 | planned |  |
| 27.21 | Test at minimum | Product present but unaffected version. | 119.10 | planned |  |
| 27.22 | Test at minimum | Product present with unknown version. | 119.10 | planned |  |
| 27.23 | Test at minimum | Verified installed security update. | 119.10 | planned |  |
| 27.24 | Test at minimum | Applicable superseding security update. | 119.10 | planned |  |
| 27.25 | Test at minimum | Compensating control without confirmed remediation. | 119.10 | planned |  |
| 27.26 | Test at minimum | New customer onboarding against existing intelligence. | 119.12 | planned |  |
| 27.27 | Test at minimum | Ransomware campaign targeting a specific industry. | 119.10 | planned | non-CVE threat records from 119.8 |
| 27.28 | Test at minimum | Vendor supply-chain incident. | 119.10 | planned | non-CVE threat records from 119.8 |
| 27.29 | Test at minimum | AI disabled. | 119.27 | done v3.17.NEXT | AI off hides and refuses every assist (`test_ti_ops::AIAssistTests`); everything else runs without AI |
| 27.30 | Test at minimum | Restricted technician permissions. | 119.2 | planned | each UI/API id adds its own isolation test |
| 27.31 | Test at minimum | Cross-customer isolation. | 119.2 | planned | each UI/API id adds its own isolation test |
| 27.32 | Test at minimum | Unauthorized API access. | 119.2 | planned | each UI/API id adds its own isolation test |
| 27.33 | Test at minimum | Duplicate ticket prevention. | 119.18 | planned |  |
| 27.34 | Test at minimum | Remediation verification. | 119.18 | planned |  |
| 27.35 | Test at minimum | Module disabled. | 119.2 | partial v3.17.NEXT — every task idle while the module or its switch is off (`test_ti_foundation::SchedulerTests`); pages tested by their ids |  |
| 27.36 | Test at minimum | Large inventory performance. | 119.29 | done v3.17.NEXT | `test_ti_ops::LargeInventoryPerformanceTests` (fixture data) |
| 27.37 |  | Include an end-to-end mixed-vendor acceptance test. | 119.30 | done v3.17.NEXT | `test_ti_ops::MixedVendorAcceptanceTests` (fixture data) |
| 27.38 |  | Customer 1 has a manually documented external IIS service. Customer 2 has relevant inventory through NinjaOne. Customer 3 has relevant inventory through Datto RMM. Customer 4 has relevant inventory through rem0te. Customer 5 has relevant inventory through CSV import. Customer 6 uses an unaffected product. Customer 7 has insufficient information. | 119.30 | done v3.17.NEXT | the seven customers of demo_intel.CUSTOMERS (`test_ti_ops::MixedVendorAcceptanceTests`) |
| 27.39 |  | Import a synthetic advisory and demonstrate that all relevant customers are identified regardless of data source, with correct confidence levels, evidence and isolation. | 119.30 | done v3.17.NEXT | synthetic CVE-2099-0001 through the ingest API; statuses, evidence and isolation asserted |
| 27.40 |  | Verify the actual UI with browser-based testing where available. | 119.30 | planned | no browser-based UI verification yet (2026-12-15: no browser in the build environment) |
| 27.41 |  | Do not mark a feature complete solely because a database model, placeholder page or provider dropdown exists. | 119.30 | done v3.17.NEXT | the acceptance test drives the real pipeline, not models or placeholders |
| 27.42 |  | Clearly distinguish automated fixture testing from verified live integration testing. | 119.30 | done v3.17.NEXT | docs and roadmap say fixture-tested; no live integration test is claimed |

Rows: 880.
