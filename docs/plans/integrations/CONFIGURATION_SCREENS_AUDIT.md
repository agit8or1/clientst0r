# Integration configuration screens: audit and plan

Owner request, 2026-12-09: "Each integration should have its OWN configuration screen" — for example, every
accounting provider shared one form with a provider drop-down.

Audit of commit b67f379fa (read from the code: models, forms, views, templates, providers). Roadmap item: 113.14 in
[docs/ROADMAP.md](../../ROADMAP.md#phase-113).

## Before: who shared a screen

| Category | Models | Create / edit (before) | Template | Shared? | Auth per provider | Provider-specific settings and help |
|---|---|---|---|---|---|---|
| PSA | `integrations.PSAConnection` | `integrations:integration_create` `create/`, `integration_edit` `<pk>/edit/` | `integrations/integration_form.html` | Yes — 10 providers, JS shows/hides credential groups | CW Manage public/private key + company + client ID; Autotask user/secret/integration code; Halo OAuth client credentials; Kaseya BMS, Syncro, Freshservice, ITFlow, RangerMSP API key; Zendesk email + token; Alga key + tenant | Info boxes in JS. Required but never read: Kaseya `api_secret`, Syncro `subdomain`, Freshservice `domain`, Zendesk `subdomain`; RangerMSP `account_id` optional and unused |
| RMM | `integrations.RMMConnection` | `rmm_create` `rmm/create/`, `rmm_edit` `rmm/<pk>/edit/` (+ Rem0te wizard) | `integrations/rmm_form.html` | Yes — 6 providers, JS show/hide | NinjaOne OAuth (see findings); Datto key + secret; CW Automate user/password (+ client ID); Atera, Tactical, Rem0te API key; ticket pairing HMAC (Ed25519 for Rem0te) | CW Automate `server` required but never read |
| Accounting | `integrations.AccountingConnection` | `accounting_create`, `accounting_edit` | `integrations/accounting_form.html` | Yes — every field for every provider, no JS | QuickBooks Online and Xero: OAuth 2.0 code flow (client ID/secret, then Connect) | QBO: default item, item mappings, realm from callback; Xero: tenant from `/connections`; webhook key per provider. `default_tax_rate` never read |
| Distributors | `integrations.DistributorConnection` | `distributor_create`, `distributor_edit` | `integrations/distributor_form.html` | Yes — no show/hide | OAuth 2.0 client credentials (Ingram Micro Xvantage, Pax8, TD Synnex) | Customer number (Ingram, Synnex; not Pax8); Synnex `country` read but not settable |
| Warranty | `integrations.WarrantyConnection` | inline create on `warranty_list`, `warranty_edit` | `warranty_list.html` / `warranty_form.html` | Create shared (all inputs); edit already per provider (`WARRANTY_FIELDS`) | Dell OAuth or legacy key; HP OAuth; Lenovo ClientID header; HPE/manual none | — |
| Payments | `integrations.PaymentConnection` + `payments.GatewaySettings` | `payments:connection_create`, `connection_edit` | `payments/connection_form.html` | Yes — all fields | Stripe secret/restricted key; GoCardless access token | Stripe `publishable_key` stored but unused; `environment` GoCardless only |
| MDM | `mdm.MdmConnection` | `mdm:connection_create`, `connection_edit` | `mdm/connection_form.html` | Yes — every field rendered (a per-provider map existed but the template ignored it) | Intune, Jamf, ABM OAuth client credentials (ABM with ES256 key); Kandji token; Android service account | Least-privilege help per provider in a side card |
| Backup monitoring | `backup_monitoring.BackupConnection` | `connection_create`, `connection_edit` | `backup_monitoring/connection_form.html` (`form.as_p`) | Yes | PBS API token; Comet, Veeam user/password; restic/Borg/Kopia signed push | — |
| Security vendors | `security_alerts.SecurityVendorConnection` | `connection_create`, `connection_edit` | `security_alerts/connection_form.html` | Yes — 16 vendors, free-form credential blob | Every vendor webhook-only today (the Defender adapter is a stub) | Category picked by hand |
| Office editors | `office.EditorInstance` | `office:instance_new`, `instance_edit` | `office/settings/instance_form.html` | Yes | ONLYOFFICE JWT secret; Collabora WOPI proof key (no secret) | — |
| Tax | `integrations.TaxConnection` + `tax.TaxSettings` | `tax:settings` (one settings page) | `tax/settings.html` | Yes — Avalara and TaxJar inputs always shown | Avalara account + license key + company; TaxJar token | Single active mode per install |
| SMS | `core.SystemSetting` | `core:settings_sms` | `core/settings_sms.html` | Yes — one active provider per install | Twilio, Plivo, Vonage, Telnyx (Telnyx ignores `account_sid`) | — |
| AI (OPTIONAL AI) | `psa_ai.AIModelProfile`; legacy `.env` keys | `psa_ai:profiles`; `core:settings_ai` | profile form; `core/settings_ai.html` | Profiles per model; legacy page one screen | Anthropic, OpenAI keys; Ollama URL | Ollama URL change is a protected change |
| UniFi, Omada, Grandstream, Microsoft 365 | own models | own create/edit views | own templates | No — already one screen each | — | — |
| SIEM endpoints | `security_alerts.SIEMWebhookEndpoint` | `siem_endpoint_create` | own form | No providers (formats cef/json/syslog) | generated token + HMAC | — |

## After (v3.17.NEXT)

Framework: `integrations/provider_screens.py` (`ProviderSpec`, `ProviderCategory`, `redirect_to_picker`), form mixin
`integrations.forms.ProviderScreenMixin`, templates `integrations/_provider_header.html`, `_provider_tiles.html`,
`_provider_form_fields.html`, `provider_picker.html`, styles `static/css/provider_screens.css` (design tokens only).

| Category | Provider screen | Picker (tiles) | Old create URL | Specs |
|---|---|---|---|---|
| Accounting | `/integrations/accounting/<provider>/new/` | `/integrations/accounting/` | redirects to the picker | `integrations/provider_catalog.py` `ACCOUNTING` |
| Distributors | `/integrations/distributors/<provider>/new/` | `/integrations/distributors/` | redirects | `DISTRIBUTORS` |
| Warranty | `/integrations/warranty/<provider>/new/` | `/integrations/warranty/` | inline form removed | `WARRANTY` |
| PSA | `/integrations/psa/<provider>/new/` | `/integrations/psa/new/` | redirects | `PSA` |
| RMM | `/integrations/rmm/<provider>/new/` | `/integrations/rmm/new/` | redirects | `RMM` |
| MDM | `/device-management/connections/<provider>/new/` | connection list | redirects | `mdm/provider_screens.py` |
| Backup monitoring | `/backup-monitoring/connections/<provider>/new/` | connection list | redirects | `backup_monitoring/provider_screens.py` |
| Payments | `/payments/connections/<provider>/new/` | `/payments/` | redirects | `payments/provider_screens.py` |
| Security vendors | `/security/connections/<provider>/new/` | connection list | redirects | `security_alerts/provider_screens.py` |
| Office editors | `/office/settings/instances/<provider>/new/` | `/office/settings/` | redirects | `office/provider_screens.py` |

Rules every screen follows:

- The provider comes from the URL (new) or the stored connection (edit); a posted provider value is ignored, so a
  connection's type can't be changed by editing it.
- Only the provider's fields are on the screen. A field not on it is not touched on save (nothing stored is lost).
- Secrets are write-only ("(unchanged)" / "Stored encrypted — leave blank to keep"); blank keeps the stored value.
- Every permission, ownership, audit and protected-change check of the old view is kept: the old views now take the
  provider as an argument instead of reading it from a drop-down.
- A POST to an old create URL that names a provider is still accepted (scripts and bookmarks keep working).
- A stored connection of a type without a spec (legacy or unavailable) still opens, with every field of its
  category.

## Findings outside the screens (not changed here)

1. **NinjaOne cannot authenticate as configured.** The form stores `client_id`, `client_secret` and `refresh_token`;
   the provider reads only `access_token` and nothing exchanges the others for one (needs a token exchange and a
   NinjaOne tenant to verify). Planned as 63.20.
2. Listed providers with no implementation: distributors D&H, ScanSource, QBS, Westcoast; accounting FreshBooks,
   Wave, Zoho Books, Sage Business Cloud. Shown as "Not supported yet", never offered for saving.
3. Settable only outside the UI: `base_url` on accounting, warranty and payment connections (no sandbox host for
   QuickBooks Online); Collabora `provider_options` (`manage.py office_collabora`). Distributor `country` is now on
   the TD Synnex and Ingram Micro screens.
4. Ingram Micro paths are hard-coded to `/sandbox`.
5. Unused stored values: accounting `default_tax_rate`, Stripe `publishable_key`.
6. Not audited: PSA create/edit, RMM create and credential changes, backup connection create/edit, security vendor
   create/edit and webhook regeneration.
7. Tax, SMS and the legacy AI settings page are one-active-provider settings pages, not connection lists; they still
   show every provider's inputs on one page. Planned as 113.15.
