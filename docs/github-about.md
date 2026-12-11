# GitHub repository metadata

What to put in the repository's **About** panel (the sidebar on
<https://github.com/agit8or1/clientst0r>) and why. Settings live under the ⚙️ next to
"About" on the repo home page — they are not stored in the repository, so this file is the
record of what they should say.

---

## Proposed 2026-12-10 (README overhaul)

Proposed with the README and product presentation overhaul. Not applied yet: repository settings are changed by a
maintainer by hand (Settings → General, and the ⚙️ next to "About").

**Description** (239 characters):

> Open-source, self-hosted MSP operations platform with PSA, Service Intelligence, private AI technician assistance, Customer 360, IT documentation, encrypted credentials, network infrastructure mapping and business management. MIT licensed.

Every item maps to shipped code: the PSA and dispatch console (Phase 114), Service Intelligence (Phase 115), private AI technician
notes (115.5, 115.6; OPTIONAL AI, off by default), Customer 360 (Phase 116), documentation, the AES-256-GCM vault,
the hardware inventory and IPAM, and billing and Business Overview.

**Website:** keep `https://mspreboot.com` (there is still no dedicated product site and no public demo).

**Topics** (20, GitHub's limit):

```
msp
psa
it-documentation
service-desk
helpdesk
self-hosted
open-source
password-vault
asset-management
network-documentation
ipam
ticketing-system
ai-assistant
it-management
crm
django
docker
multi-tenant
cable-management
python
```

Compared with the 2026-11-07 set: adds `ipam`, `ticketing-system`, `ai-assistant`, `it-management` and `crm`;
drops `ticketing` (replaced by `ticketing-system`), `knowledge-base`, `ldap`, `sla` and `network-diagram` to stay
within 20. `ai-assistant` is accurate only because the AI features ship; they remain optional and off by default.

**Social preview:** `docs/images/github/social-preview.png` (1280×640), rebuilt by
`scripts/demo/build_social_preview.py` from `client-dashboard-dark.png` and `rack-elevation-dark.png`: the wordmark,
"The MSP operations platform you actually own." and two real screenshots. Upload under **Settings → General → Social
preview → Edit → Upload an image**.

---

## Description

Keep it under GitHub's 350-character limit, lead with the positioning sentence, and only
claim what ships.

> Self-hosted IT documentation and service desk for MSPs. Client assets, runbooks, an
> encrypted credential vault, native ticketing with SLAs, contracts and invoices, and the
> physical network drawn: racks, switch ports, cables and patch panels. Multi-tenant, on
> your own infrastructure. Django 6 + MariaDB, Docker or one-line install.

Applied 2026-11-07 (331 characters). It names the hardware inventory (Phase 55,
v3.17.630) because the README and the social preview now lead with it.

**Proposed 2026-11-15** (332 characters; not applied yet), after the v3.17.680
navigation work (client workspace, Ctrl+K Go to):

> Self-hosted IT documentation and service desk for MSPs. Client workspaces, assets,
> runbooks, an encrypted credential vault, native ticketing with SLAs, contracts and
> invoices, and the physical network drawn: racks, switch ports, cables. Multi-tenant, with
> Ctrl+K search across it all. Django 6 + MariaDB, Docker or one-line install.

**Shorter variant**, if the panel feels crowded:

> Self-hosted IT documentation and service desk for MSPs — client assets, runbooks, an
> encrypted vault, native ticketing with SLAs and billing, and the physical network, on
> your own infrastructure.

### Why this over the current description

The description in place at the time of writing opens with "Open-source self-hosted MSP
platform", which does not say what the product *does* until the second clause, and then
lists fourteen nouns. The replacement leads with the one sentence an evaluating MSP owner
needs, and keeps the feature list to the four things that distinguish it.

## Website

**Set to `https://mspreboot.com`** (applied 2026-09-15).

The previous value, `https://clientst0r.mspreboot.com/`, had no DNS record, so the About
panel was linking visitors to a host that did not resolve. `mspreboot.com` resolves, and
is the consulting practice the project comes from, which makes it the most relevant
*verified* URL available.

There is no dedicated Clientst0r product site. If one is stood up later, prefer it here —
a product site serves someone looking for the software better than a consulting site does
— and keep the MSP Reboot links in the README and the gallery either way.

**There is no public demo instance**, so no demo URL belongs here, and the README does not
advertise one.

## Topics

Each of these maps to functionality that exists in the codebase today.

```
msp
self-hosted
it-documentation
service-desk
ticketing
psa
asset-management
password-vault
knowledge-base
multi-tenant
ldap
sla
helpdesk
network-documentation
network-diagram
cable-management
django
python
docker
open-source
```

Applied 2026-11-07. This is 20, GitHub's limit, so a new topic has to replace one.
`network-documentation`, `network-diagram` and `cable-management` cover the hardware
inventory (v3.17.630): device and patch-panel artwork, cable tracing, and connectivity and
VLAN diagrams generated from the records. `ldap` was recommended earlier but had not
been applied.

### Changes from the current topic set

| Topic | Action | Reason |
|---|---|---|
| `multi-tenant` | **add** | Per-organization scoping is the core data model, and it is what MSP buyers search for. |
| `sla` | **add** | SLA timers with pause logic are implemented in the ticket engine. |
| `helpdesk` | **add** | Common search term for the service-desk half of the product. |
| `ldap` | **add** | LDAP / Active Directory sign-in ships (v3.17.608). |
| `docker` | **add** | First-class install path with a published image at `ghcr.io/agit8or1/clientst0r`. |
| `it-glue-alternative` | **remove** | Competitor name in project metadata; the importer guides under `docs/` cover moving data in. |
| `hudu-alternative` | **remove** | Same. |
| `rmm` | **remove** | Clientst0r integrates with RMM tools but is not one — the topic invites the wrong expectation. |
| `workflow-engine` | keep or drop | Accurate (workflow rules ship), but lower search value than the additions above. Drop it if you need the slot. |

Existing topics kept as-is: `msp`, `self-hosted`, `it-documentation`, `service-desk`,
`ticketing`, `psa`, `asset-management`, `password-vault`, `knowledge-base`, `django`,
`python`, `open-source`.

## Other repository settings worth checking

- **Check that Releases keep up with the code.** Every version bump creates a tag, but a
  GitHub Release is only published when one is cut for that tag. The README's release
  badge shows the newest *published Release*, not the newest tag, so compare it with
  `config/version.py` and cut Releases for recent tags when the two drift apart.
- **Social preview image** — use `docs/images/github/social-preview.png` (1280×640, the
  size GitHub wants): the wordmark, a one-line pitch, and the dashboard and rack
  screenshots. GitHub has no API for this, so upload it by hand under **Settings → General
  → Social preview → Edit → Upload an image**. Rebuild it whenever those two screenshots
  change noticeably: `/usr/bin/python3 scripts/demo/build_social_preview.py` (system
  Python with Playwright) rebuilds it from `client-dashboard-dark.png` and
  `rack-elevation-dark.png` (since 2026-12-10).

## Related links to keep visible

Clientst0r is built by the people behind **[MSP Reboot](https://mspreboot.com)**, an MSP
consulting practice. The README carries a link in its top navigation and a short section
near the bottom; the screenshot gallery carries one in its footer.

Keep that description accurate. Clientst0r is self-hosted software. MSP Reboot sells
**consulting** — pricing, operations, margins, service delivery and technology strategy —
and separately offers **optional managed hosting and commercial support for Clientst0r**
for teams that would rather not run it themselves.

What must not drift is the line between the two: the software itself is MIT-licensed and
every first-party feature works, unrestricted, on a self-hosted install. Hosting and
support buy time and infrastructure, never access to functionality. Do not describe MSP
Reboot as a tools catalogue or a sponsor, and do not imply a specific service-level
commitment here — point at mspreboot.com for scope and pricing instead.
