# Known limitations

Consolidated list of stated gaps and blockers, as of `main` v3.17.912 (`0c2d64062`), 2026-12-20. Sources:
`docs/feature-inventory.json` (`readiness_gap`, `scope_reason`), `SECURITY.md` (Known Limitations),
`docs/CLIENT_DATA_PROTECTION.md` (Limitations), `INTEGRATION_COORDINATION.md` and the code. Each row names the
roadmap id that tracks it; work items are in [IMPLEMENTATION_TRACKER.md](IMPLEMENTATION_TRACKER.md).

## Documented security limitations and their current state

Checked against the code on 2026-12-20.

| Limitation (as documented) | Current state in the code | Tracker |
|---|---|---|
| **Audit log deletion.** The audit log is tamper-evident, not tamper-proof: entries are hash-chained and sealed every 5 minutes, but someone holding the database and key can rewrite it; Django admin cannot delete entries; the Maintenance clean-up is a two-administrator protected change and archives before deleting; `manage.py audit_chain prune` on the server still works (recorded and e-mailed); "there is no automatic retention" | Still accurate. `audit/chain.py` `prune_before` removes only sealed rows from the start of the chain, after archiving; `tech_access/services.py` makes the web clean-up a requested-and-approved change; `audit/shipping.py` sends sealed entries to an external syslog/HTTPS copy when configured. Since 151.8 `AuditRetentionPolicy` (`audit/models.py`, `audit_retention_policies`) sets a **minimum** keep period per class that a clean-up will not cross — clean-up itself is still manual, not automatic. Without an external copy the server's own copy is the only one | 151.8 (in progress on another branch) |
| **Identity-provider authentication.** `docs/CLIENT_DATA_PROTECTION.md` says "Azure AD single sign-on skips TOTP" | Narrower than documented. `accounts/middleware.py` skips the TOTP step for a Microsoft sign-in only when Microsoft reports MFA for it or `AZURE_SSO_TRUSTED_AS_2FA` is set (audited as `azure_ad_2fa_bypass`), and for an OIDC sign-in only when the provider is configured to accept the identity provider's MFA and the token shows it (audited as `oidc_sso_2fa_accepted`); other SSO sessions still need the code (`core/security_features.py`). The wording in CLIENT_DATA_PROTECTION.md is corrected in the same commit as this file. Entra ID `response_mode=form_post` is not implemented | 117.139 (in progress on another branch) |
| **Mobile token expiration.** "Mobile app tokens last until revoked unless `MOBILE_TOKEN_TTL_DAYS` is set" | Resolved in v3.17.NEXT (8.22): `config/settings.py` reads `MOBILE_TOKEN_TTL_DAYS` from `.env` (default 90 days after sign-in or refresh; `0` explicitly turns expiry off and the security features page then shows a warning). Tokens issued before the upgrade get an expiry from their last use, with at least 7 days of grace. Revocation unchanged. Found 2026-12-20 | 8.22 |
| Mobile sign-in second-factor tokens are held per worker process | Unchanged | 117.73 |
| CSP still allows inline styles and uses `report-uri` | Unchanged | 117.74 (in progress on another branch) |
| Some views treat any MSP staff member as covering every customer for rows; name-only customer pickers | Partly fixed | 117.4 (in progress on another branch) |
| Record-id URLs whose record check the authorization inventory does not recognise; owner decisions INV B-4 / B-5 | Open | 117.49 (in progress on another branch) |
| A single-use vault reveal approval is not yet claimed atomically before the secret is returned | Open | 117.72 |
| OPTIONAL AI high-impact suggestions need one human approval unless the second approver is turned on | By design, configurable | 117.66 |
| Signed preview-channel builds are off by default pending an owner decision on key management | Owner decision | 117.56 (in progress on another branch) |
| Rem0te HTTP responses are unsigned under the contract (results arrive as signed events over TLS) | Accepted | 117.18 |
| Backup archives and AI-gateway-sealed keys are not re-encrypted by key rotation | Accepted | — |
| Vault: envelope writes off until migration tooling switches them on; host-proof vault not browser-run; attachments not encrypted at rest | In progress | 151.6, 151.9, 151.16, 151.18 (in progress on other branches) |

## Blockers by kind

### Vendor accounts and credentials (no sandbox available here)

Every integration below is built from the vendor's published API documentation and tested against recorded or mocked
responses only. None has been run against a live or sandbox account. Details per integration:
[PRODUCTION_READINESS.md — external integration validation](PRODUCTION_READINESS.md#external-integration-validation).

- RMM: NinjaOne (63.20), Datto RMM, Atera, ConnectWise Automate, ConnectWise RMM (63.30), Kaseya VSA 10 (63.29),
  N-central (63.27), N-sight (63.28), Syncro RMM (63.26, in progress on another branch), Tactical RMM, MeshCentral
  (63.32), Pulseway (63.31); policy assignment per provider (63.24, future).
- PSA ticket mirrors: ConnectWise PSA, Autotask (51.102), HaloPSA, Syncro, ITFlow, Freshservice, Zendesk, Alga PSA,
  RangerMSP, Kaseya BMS.
- Accounting, payments, tax: QuickBooks Online and Xero (71.4–71.6, 71.10, 102.13, 102.15; sandbox run 71.11 is
  future scope), Stripe (72.1), GoCardless (72.2), Avalara and TaxJar (72.5, 15.12).
- Procurement and warranty: Ingram Micro Xvantage (still on sandbox paths), Pax8, TD SYNNEX (73.2, 73.3), Dell,
  HP, Lenovo warranty (17.5, 73.5; HPE has no partner API).
- Backup: Veeam, Comet (74.2, 74.8), Proxmox Backup Server.
- Device management: Intune, Jamf, Kandji, Apple Business Manager, Android Enterprise (106.1–106.6).
- Microsoft 365 / Graph (51.59, 117.99), Google Workspace licensing (73.1).
- Security vendors: Microsoft Defender for Endpoint alert polling and isolation requests are built (84.5, 86.2;
  tested with documented responses only, not a live tenant); other native
  EDR, identity, firewall and scanner APIs are blocked on documentation and credentials (119.23–119.25, in progress on
  another branch; Phase 84 future).
- Threat-intelligence feeds tested with fixtures only (119.6–119.8, in progress on another branch).
- Document editors: ONLYOFFICE and Collabora never verified against a real editor host in the inventory (62.x).
- AI providers: Anthropic, OpenAI and Ollama never called live in tests (153.50, 117.94).
- SMS: Twilio, Plivo, Vonage, Telnyx (`core/sms.py`) — no live send recorded (113.15).

### Physical hardware and real devices

- Hardware security keys (FIDO2 USB/NFC, platform authenticators) — 151.11.
- Phones: offline mode, camera, barcode/QR, NFC, GPS, signatures and voice on a physical phone (21.1–21.7, 21.10),
  the React Native app screens (8.17), technician phone-layout acceptance (115.9, 115.16, 116.13).
- Touch drag on the dashboard editor on a real touch device (152.2).

### Peer applications

- Rem0te: see [REM0TE_COMPATIBILITY.md](REM0TE_COMPATIBILITY.md) (open differences RC-1 to RC-11).
- OPNMGR, m0nitor, St0r: need an agreed Agit8or Connect capability or a versioned service API (119.26, 74.7, 82.13).
- Agit8or Identity single sign-on between the apps (80.4–80.6, future).

### Owner decisions

- Dashboard visual acceptance against the owner's mockup — the image has not been received (152.16 and dependants).
- Signed preview builds by default and key management (117.56); making cross-peer legs required checks (117.17).
- Authorization inventory review items INV B-4 / B-5 (117.49).
- OpenPGP signature checks need a new dependency (119.7).
- Agit8or Identity deployment (80.1, 80.4).
- Imported invoice history handling (95.8); vendor follow-up date on tickets (113.17).
- Link-layer (SNMP/LLDP/CDP) collection was declined; topology views have no link-layer data source (33.0, 108.4).
- Whether the competitive program re-scopes the future-scope phases into the current scope
  (see [PRODUCTION_READINESS.md](PRODUCTION_READINESS.md#program-scope)).
- Recording the coverage ratchet baseline from the first complete run on `main` (83.71%, run 50617779543,
  2026-12-20; `scripts/ci/coverage-baseline.json` still `null`).

## Platform limits

- **Scale.** Measured: dashboard at 10,000 customers on an isolated dataset (152.77, 152.78 — Needs Attention
  0.4–0.8 s, map data and client health near or above 1 s); synthetic 10/100, 60/1,200 and 200/5,000 page budgets
  (113.7, SQLite, single request). Not measured: 250/5,000 and 500/10,000 across the main pages, concurrent load,
  MariaDB at those sizes (153.150, new).
- **High availability.** Only single-host installs (native or Docker) are documented and tested; no supported
  multi-host topology or failover test (59.12, new). A fresh MariaDB install takes about 49 minutes (51.158, in
  progress on another branch).
- **Restore.** Restore verification exists (weekly off-host verification, `vault_migrate restore-test`, upgrade
  rehearsals); no timed restore of a large dataset (59.13, new). MySQL/MariaDB dumps are not restored by the
  restore test (151.18).
- **Search.** No MariaDB/PostgreSQL full-text index; production-sized timing not done (113.30, in progress on another
  branch).
- **Large modules.** `psa/models.py` (9,504 lines), `core/models.py`, `integrations/models.py`, `core/navigation.py`,
  `core/dashboard_widgets.py` are above 2,000 lines (153.71, in progress on another branch).
