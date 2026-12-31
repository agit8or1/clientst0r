# Cryptographic Security

Shows where cryptography is used at each customer and compares it with published transition dates, including the move
to post-quantum cryptography. This guide covers the parts that exist today. The
[roadmap](ROADMAP.md#phase-158) lists what is still planned.

The module works from records you authorize. It scans nothing, attacks nothing and stores no keys or passwords.

## Turning it on

The module is **off by default**.

1. A superuser switches on *Cryptographic Security* in **Administration → Modules → Optional Modules**.
2. In **Administration → Modules → Cryptographic Security**, switch on *Inventory collection*.
3. Open **Security → Cryptographic Security**, choose a customer and switch the module on for that customer.
4. Create a **collection authorization** for the customer.

Switching the module off hides it, stops it and keeps every record.

## Collection authorizations

Evidence is accepted only while an approved authorization covers the customer, the source, the kind of record and the
asset. The page shows exactly which assets are covered before you approve it with your password.

- An asset under *Never these assets* stays out, even if another authorization includes it.
- Assets added later are covered only if you ticked *Every managed asset*.
- Revoking works at once, also for an import that is running.
- With *A second person approves* switched on, you can't approve your own request.

## Emergency stop

**Stop everything now** on the settings page pauses collection, scheduled assessments and integrations for every
customer. Stored records stay readable. Lifting the stop needs your password.

## Reading the inventory

Each line is one use of an algorithm, with the source, the date and the confidence of the evidence.

| Result | Meaning |
|---|---|
| Not allowed | The policy does not allow it for new use |
| Being phased out | Still allowed, with a known end date where the source gives one |
| Meets the policy | A rule names it as acceptable, and current evidence shows it in use |
| Unknown | Not recognized, no rule, no key size, evidence too old, or sources disagree |
| Not in use | The latest evidence says it is switched off or removed |

*Unknown* never counts as meeting the policy. A phased-out algorithm does not mean that a system was compromised.

The comparison uses the
[NIST transition dates of 2026-12-30](https://csrc.nist.gov/projects/crypto-transitions/timelines). They bind US federal
use. For everyone else they are a recommendation.

## Who can do what

Roles are described in [Roles and access](ROLES_AND_ACCESS.md). No built-in role may delete assessment data. Customers
see nothing of this module today.

## Importing and exporting

**Import** on a customer's page reads CSV, Excel, JSON and CycloneDX files. You see what a file contains, and what is
left out and why, before anything is stored.

- Assets are matched by exact name. A name that matches none or several assets is reported, never guessed.
- A file with a private key, or with a column for passwords or keys, is refused as a whole.
- Files with more than 200 records are imported in the background within a few minutes.
- The uploaded file is stored encrypted and deleted once you import or discard it.

**Export** on the inventory page gives a CSV file or a CycloneDX 1.6 file. Every export is recorded in the audit log.
