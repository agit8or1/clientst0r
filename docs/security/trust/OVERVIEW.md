# Security overview

A short answer for someone who has to decide whether to trust Clientst0r. Written for version 3.17.930 and checked against
its source on 2026-12-29. The proof behind each statement is in [EVIDENCE.md](EVIDENCE.md).

## What it protects, and from whom

| Protected | From | How | What remains |
|---|---|---|---|
| Vault passwords and one-time codes | Users without permission at that customer | A separate reveal permission, optional approval by a second person, an audit entry before the value appears | Anyone who may reveal a value can copy it elsewhere |
| One customer's records | Users of another customer | Every page and API checks the customer of the record | The separation is in the application, not in the database. A mistake in the code can break it |
| Internal notes | Customer users | Left out of the portal, ticket pages, APIs and e-mail to customers | [CUSTOMER_VISIBILITY.md](CUSTOMER_VISIBILITY.md) lists each surface and its exceptions |
| Stored secrets | Someone who gets only the database or a backup file | AES-256-GCM with a key kept outside the database | Tickets, documents and attachments are not encrypted by the application |
| Accounts | Guessed or stolen passwords | A second factor by default, lockout, session limits | A stolen session works until it ends |

## Who keeps power

- **A server administrator** can read everything the application can, because the server holds the keys. The optional
  high-security mode encrypts chosen vault entries in the browser and is the exception.
- **A database administrator without the key** reads tickets, documents and names, but not vault values or stored secrets.
- **A superuser** has full access in the application. Keep the number small. Superuser Approval can require a second
  administrator for protected changes; it is off until you turn it on.
- **Staff** reach the customers their grants cover. **Customer users** reach their own customer.
- **The project** has no account on your installation and no remote access to it. The review found no hidden account and no
  component that reports to the project. This covers the source of this version, not the packages it depends on line by line.

## On by default, and yours to set up

| On after installation | You set it up |
|---|---|
| Second factor at sign-in, lockout, session limits | HTTPS and a reverse proxy |
| Encryption of vault values and stored secrets | A copy of the encryption key away from the server |
| Audit log | A copy of the audit log on another system |
| Content Security Policy | Backups to another place, and a restore test |
| AI off | Reveal approvals, access rules, a vault root key |

The steps are in [HARDENING.md](HARDENING.md).

## By subject

| Question | Page |
|---|---|
| Which vault operation passes which checks? | [VAULT_GATES.md](VAULT_GATES.md), [VAULT_SECURITY.md](../../VAULT_SECURITY.md) |
| What happens if I lose a key? | [KEY_RECOVERY.md](KEY_RECOVERY.md) |
| Who sees tickets, notes, time and files? | [CUSTOMER_VISIBILITY.md](CUSTOMER_VISIBILITY.md) |
| What does the server connect to? | [OUTBOUND_CONNECTIONS.md](OUTBOUND_CONNECTIONS.md) |
| What do integrations get, and how do I revoke it? | [INTEGRATION_CREDENTIALS.md](INTEGRATION_CREDENTIALS.md) |
| What goes to an AI provider? | [AI_DATA_FLOWS.md](AI_DATA_FLOWS.md) |
| How do I check a download? | [VERIFY_A_RELEASE.md](VERIFY_A_RELEASE.md) |
| Which versions get fixes? | [SUPPORT_AND_ADVISORIES.md](SUPPORT_AND_ADVISORIES.md) |

## If something is compromised

| What | What an attacker gets | What to do first |
|---|---|---|
| A technician's account | What that person's grants allow; approvals still apply where they are set | Deactivate the account, end its sessions, change the passwords it revealed (the audit log lists them) |
| The database or a backup, without the key | Records in clear text; vault values stay encrypted | Tell the affected customers. Reset user passwords |
| The server or the encryption key | Everything | Rebuild the server, rotate the key and change every stored credential at its source |
| An update channel | A changed update, if it also carries a valid signature | [Verify the release](VERIFY_A_RELEASE.md). The in-app update refuses an unsigned release |

## Independent review

None so far: no outside audit and no penetration test. The results here are the project's own checks.
[INDEPENDENT_REVIEW_SCOPE.md](INDEPENDENT_REVIEW_SCOPE.md) is a prepared scope for the first one.
