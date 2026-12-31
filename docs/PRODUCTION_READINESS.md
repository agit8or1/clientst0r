# Production readiness

Four separate measures for Clientst0r, never combined into one number. State as of `main` v3.17.912
(`0c2d64062`) plus the planned items added on 2026-12-20 by the competitive readiness gap analysis
([tracker](IMPLEMENTATION_TRACKER.md)). Recompute with the commands under [How computed](#how-computed).

## The four percentages

| Measure | Value | Count | What it means |
|---|---:|---|---|
| **Development completion** | **96.8%** | credit over 1,315 current features: 1,244 complete, 27 substantial, 17 partial, 0 early, 27 not started | How much of the current scope is built (credit 100/75/50/25/0) |
| **Automated validation** | **96.3%** | 1,266 of 1,315 current features cite existing test classes (`path::Class`) | Features covered by automated tests the generator checks exist. With recorded manual verifications as well (the roadmap's "Testing & validation"): 1,279 of 1,315 = 97.3% |
| **External integration validation** | **3.1%** | 2 of 64 external integrations have a recorded run against a real peer or provider | Integrations exercised against a live or sandbox counterpart, not only mocked or recorded responses ([register](#external-integration-validation)) |
| **Production readiness** | **74.9%** | 985 of 1,315 current features `ready` | Complete, tested and no known gap (`readiness_gap` empty) |

Read together: nearly everything in the current scope is built and has automated tests, but a quarter of it still
has a known gap — most often "never run against a real account", "not checked by hand in a browser" or "not
verified on a device" — and almost no vendor integration has been run against a live account.

### Program scope

The percentages above use the roadmap's **current scope**. 147 features are `future` scope (phases that are planned
but "view later", items conditional on another product, optional enhancements). Many of them are exactly the
capabilities the competitive program asks for: usage billing from verified counts (Phase 92), the customer command
center portal (77), wallboard presentation mode (83), security vendor connectors (84), operations center (85),
alert routing and on-call (87), customer review reports (89), quote builder (103), deposits and change orders (104),
Microsoft 365 administration (109), one set of report definitions (110.1–110.3, 110.7, 110.8).

If the program brought every future-scope feature into scope (1,462 features), the same measures would be:

| Measure | Current scope (1,315) | Program scope (1,462) |
|---|---:|---:|
| Development completion | 96.8% | 87.8% |
| Automated validation | 96.3% | 87.7% |
| Production readiness | 74.9% | 67.4% |

Whether to re-scope those phases is an **owner decision**; this analysis did not change any feature's scope.

## Per program phase

From `docs/feature-inventory.json`, current scope. Roadmap phases are mapped to the 13 program phases once each
(phases that fit none are under "Other").

| Program phase | Roadmap phases | Current features | Development | Test evidence | Ready | Future-scope features |
|---|---|---:|---:|---:|---:|---:|
| 1 Enterprise PSA | 10, 11, 14, 25, 35, 52, 60, 91, 93, 114 | 134 | 100.0% | 100.0% | 94.8% | 0 |
| 2 Contracts, billing, financial | 1, 3, 15, 27, 36, 44, 69, 70, 71, 72, 92, 101, 102 | 96 | 100.0% | 100.0% | 74.0% | 8 |
| 3 CRM, sales, procurement, quotes, warranty | 4, 5, 13, 65, 68, 73, 97, 98, 103, 104 | 51 | 100.0% | 100.0% | 80.4% | 32 |
| 4 Rem0te integration and ticket workspace | 63, 79 | 49 | 99.5% | 100.0% | 69.4% | 13 |
| 5 Documentation and physical infrastructure | 16, 17, 22, 32, 33, 34, 53, 55, 62, 107, 108 | 84 | 100.0% | 100.0% | 81.0% | 9 |
| 6 Credential and access governance | 28, 31, 37, 57, 64, 80, 81, 111, 151 | 77 | 91.2% | 97.4% | 64.9% | 4 |
| 7 Customer 360 and vCIO | 66, 75, 78, 89, 116, 118 | 89 | 98.9% | 97.8% | 66.3% | 2 |
| 8 AI and service intelligence | 56, 76, 90, 105, 115 | 36 | 100.0% | 100.0% | 72.2% | 9 |
| 9 Portal and co-managed IT | 12, 40, 54, 77 | 43 | 97.7% | 97.7% | 97.7% | 3 |
| 10 Integration ecosystem | 9, 74, 82, 84, 106, 109, 119 | 67 | 93.3% | 97.0% | 40.3% | 18 |
| 11 Migration and import | 61, 95 | 14 | 85.7% | 85.7% | 71.4% | 3 |
| 12 Performance, quality, deployment | 42, 49, 51, 59, 94, 117, 153 | 314 | 93.9% | 94.9% | 73.6% | 2 |
| 13 Reporting and dashboards | 19, 26, 47, 83, 110, 152 | 58 | 88.8% | 89.7% | 56.9% | 12 |
| Other | remaining phases | 203 | 99.4% | 97.5% | 81.8% | 32 |

Integration readiness (phase 10, 40.3%) and reporting (phase 13, 56.9%) are the weakest; phase 9 looks strong only
because the customer command center (Phase 77) is almost entirely future scope.

## External integration validation

"Validated" means a recorded run against a real peer, provider account or sandbox tenant (date, by, what). Automated
tests with mocked or recorded vendor responses do not count. Sources: inventory `readiness_gap` / `verification`,
roadmap annotations, CI.

| Group | Integration | Code | Live / sandbox run | Notes and tracker |
|---|---|---|---|---|
| Peer | Rem0te | `integrations/rem0te/`, `integrations/providers/rmm/rem0te.py` | **Yes** — real Rem0te builds in CI (cross-peer baseline and latest, every push; main on a schedule) | Synthetic data, real applications; [REM0TE_COMPATIBILITY.md](REM0TE_COMPATIBILITY.md) |
| Identity | OIDC single sign-on | `oidc_sso/` | **Yes** — Keycloak, code + PKCE, `scripts/oidc/live_check.py`, 2026-12-09 | 111.5; other identity providers not run (80.3) |
| Identity | Microsoft Entra ID / Azure AD sign-in | `accounts/` (Azure SSO) | No | form_post 117.139 |
| RMM | NinjaOne | `integrations/providers/rmm/ninjaone.py` | No | 63.20 |
| RMM | Datto RMM | `rmm/datto.py` | No | — |
| RMM | Atera | `rmm/atera.py` | No | — |
| RMM | ConnectWise Automate | `rmm/connectwise_automate.py` | No | — |
| RMM | ConnectWise RMM | `rmm/connectwise_rmm.py` | No | 63.30 |
| RMM | Kaseya VSA 10 | `rmm/kaseya_vsa.py` | No | 63.29 |
| RMM | N-able N-central | `rmm/nable_ncentral.py` | No | 63.27 |
| RMM | N-able N-sight | `rmm/nable_nsight.py` | No | 63.28 |
| RMM | Syncro | `rmm/syncro_rmm.py` | No | 63.26 (in progress on another branch) |
| RMM | Tactical RMM | `rmm/tactical_rmm.py` | In live use | In live use, confirmed by the project owner on 2026-12-31; no test run with a version is recorded |
| RMM | MeshCentral | `rmm/meshcentral.py` | No | 63.32 |
| RMM | Pulseway | `rmm/pulseway.py` | No | 63.31 |
| PSA mirror | ConnectWise PSA | `integrations/providers/connectwise.py` | No | — |
| PSA mirror | Autotask | `integrations/providers/autotask.py` | No | 51.102 |
| PSA mirror | HaloPSA | `integrations/providers/halo.py` | No | — |
| PSA mirror | Syncro | `integrations/providers/syncro.py` | No | — |
| PSA mirror | ITFlow | `integrations/providers/itflow.py` | No | — |
| PSA mirror | Freshservice | `integrations/providers/freshservice.py` | No | — |
| PSA mirror | Zendesk | `integrations/providers/zendesk.py` | No | — |
| PSA mirror | Alga PSA | `integrations/providers/psa/alga.py` | No | — |
| PSA mirror | RangerMSP | `integrations/providers/psa/rangermsp.py` | No | — |
| PSA mirror | Kaseya BMS | `integrations/providers/kaseya.py` | No | — |
| Accounting | QuickBooks Online | `providers/accounting/quickbooks_online.py` | No | 71.4–71.6, 71.10, 102.13, 102.15; 71.11 sandbox (future) |
| Accounting | Xero | `providers/accounting/xero.py` | No | same |
| Payments | Stripe | `providers/payment/stripe.py`, `payments/` | No | 72.1 |
| Payments | GoCardless | `providers/payment/gocardless.py` | No | 72.2 |
| Tax | Avalara | `providers/tax/avalara.py` | No | 72.5 |
| Tax | TaxJar | `providers/tax/taxjar.py` | No | 72.5 |
| Distributor | Ingram Micro Xvantage | `providers/distributors/ingram_xvantage.py` | No (still on sandbox paths) | 73.2 |
| Distributor | Pax8 | `providers/distributors/pax8.py` | No | 73.2 |
| Distributor | TD SYNNEX | `providers/distributors/synnex.py` | No | 73.3 (future) |
| Warranty | Dell | `providers/warranty/dell.py` | No | 17.5 |
| Warranty | HP | `providers/warranty/hp.py` | No | 73.5 |
| Warranty | HPE | `providers/warranty/hpe.py` | No | 73.5 (HPE offers no partner API) |
| Warranty | Lenovo | `providers/warranty/lenovo.py` | No | 17.5 |
| Backup | Veeam | `backup_monitoring/providers/veeam.py` | No | 74.2 |
| Backup | Comet | `backup_monitoring/providers/comet.py` | No | 74.2, 74.8 |
| Backup | Proxmox Backup Server | `backup_monitoring/providers/pbs.py` | No | 74.2 |
| MDM | Microsoft Intune | `mdm/providers/intune.py` | No | 106.1 |
| MDM | Jamf | `mdm/providers/jamf.py` | No | 106.1 |
| MDM | Kandji | `mdm/providers/kandji.py` | No | 106.1 |
| MDM | Apple Business Manager | `mdm/providers/abm.py` | No | 106.1 |
| MDM | Android Enterprise | `mdm/providers/android.py` | No | 106.1 |
| Cloud | Microsoft 365 (Graph) | `integrations/providers/m365.py` | No | 51.59, 117.99 |
| Cloud | Google Workspace licensing | licensing (73.1) | No | 73.1 |
| Network | UniFi | `integrations/providers/unifi.py` | In live use | In live use, confirmed by the project owner on 2026-12-31; no test run with a version is recorded |
| Network | Omada | `integrations/providers/omada.py` | No recorded run | — |
| Network | Grandstream | `integrations/providers/grandstream.py` | No recorded run | — |
| Editors | ONLYOFFICE | `office/` | No | 62.2, 62.8 |
| Editors | Collabora Online | `office/` | No recorded run in the inventory | The roadmap notes a harness run against a Collabora CODE container on 2026-11-13 (62.x); the inventory still says never verified — reconcile (CP-10.4) |
| AI (OPTIONAL AI) | Anthropic | `psa_ai/` | No | 153.50 |
| AI (OPTIONAL AI) | OpenAI | `psa_ai/` | No | 153.50 |
| AI (OPTIONAL AI) | Ollama (local) | `psa_ai/` | No | 117.94 |
| SMS | Twilio | `core/sms.py` | No | 113.15 |
| SMS | Plivo | `core/sms.py` | No | 113.15 |
| SMS | Vonage | `core/sms.py` | No | 113.15 |
| SMS | Telnyx | `core/sms.py` | No | 113.15 |
| Import (files) | IT Glue export | `imports/services/itglue.py` | No recorded real export | 61, 95.1 |
| Import (files) | Hudu export | `imports/services/hudu.py` | No recorded real export | 61, 95.1 |
| Import (files) | ITFlow export | `imports/migration/itflow.py` | No (synthetic export) | 95.2 |
| Import (files) | magicplan | `imports/services/magicplan.py` | No recorded run | — |

64 integrations counted, 2 validated (3.1%). Not counted yet: the Microsoft Defender for Endpoint connector
(`security_alerts/adapters/defender.py`; alert polling and isolation requests built v3.17.926 and tested against
Microsoft's documented responses only, no live run recorded), and OPNMGR, m0nitor and
St0r (not built; 119.26, 74.7). The planned integration validation register (59.14) would record these runs in the
product.

## Readiness gaps by kind

Classification of the 259 complete-but-not-ready current features by their `readiness_gap` text (keyword-based,
approximate): needs a live or sandbox external account ≈ 89; needs a hand check in a browser ≈ 51; needs a physical
device or hardware ≈ 7; needs a peer application ≈ 7; needs an owner decision ≈ 3; other (performance target not
met on MariaDB, follow-up item, rehearsal not run on a real install, …) ≈ 102. Details in
[KNOWN_LIMITATIONS.md](KNOWN_LIMITATIONS.md).

## How computed

- **Development completion, automated validation, production readiness**: `python3 scripts/roadmap_dashboard.py`
  computes development and readiness from `docs/feature-inventory.json` (method in
  [DEVELOPMENT_STATUS.md](DEVELOPMENT_STATUS.md)); results in `docs/dev-status.json` under `features.overall`.
  Automated validation is the share of current features with a non-empty `test_evidence` list (each entry checked
  to exist by `--check`); it excludes manual-only verifications, which the roadmap's "Testing & validation" includes.
- **Program scope**: the same formulas over `scope` in (`current`, `future`).
- **Per program phase**: the same formulas over each group's roadmap phases.
- **External integration validation**: one row per integration module in the code; a row counts as validated only
  with a recorded live or sandbox run (inventory `verification`, a dated roadmap note, or a CI job against a real
  peer). Re-check when any provider's inventory entry gains a verification.
- No percentage here is typed by hand into the README or roadmap; those surfaces come from the generator.
