# Independent review: status and scope

**Status on 2026-12-29: none.** No outside party has audited or tested Clientst0r under a contract. Security
researchers have reported problems, and [published advisories](https://github.com/agit8or1/clientst0r/security/advisories)
credit them. That is not an audit. The project's own reviews and scans are not one either.

## What to look at first

| Order | Area | Questions |
|---|---|---|
| 1 | Customer separation | Can a user of one customer read or change another customer's data through the web, REST, GraphQL, mobile API, search, exports, media files or e-mail? |
| 2 | Vault | Can anyone reveal a password without the permission, approval, second factor or audit entry? What does a stolen database, backup or key expose? |
| 3 | Sign-in | MFA bypass, account linking with single sign-on, session handling, password and e-mail change, API keys |
| 4 | Update path | Root helper, signed tags, what a stolen GitHub account or signing key allows |
| 5 | Incoming content | E-mail to ticket, uploads, webhooks, imports, documents and generated PDFs |
| 6 | Connected applications and integrations | Pairing, revoking, stored credentials, server requests to internal addresses |
| 7 | Optional AI features | What is sent, prompt injection from tickets, actions suggested by a model |

## How

- One fixed release, named by commit, on a disposable install with synthetic customers. Never on a live install.
- Source access, plus accounts for each role: administrator, technician limited to some customers, customer owner,
  customer user, and nobody.
- Out of scope unless agreed: denial of service, social engineering, GitHub, and vendors' own services.
- Report findings privately. Fixes get a regression test, and the reviewer tests the fixed version again.

## What will be published

Who did it, dates, version, scope, exclusions, method, number of findings by severity, what is fixed and what is
open, and the report itself when both sides agree. Until then this page says "none".
