# Access reviews, offboarding and break-glass accounts

Roadmap Phase 111 (items 111.2, 111.3 and 111.4). All three work standalone;
none needs single sign-on, a directory or another application.

## Periodic access reviews (111.2)

**Users & Access → Access reviews** lists every active customer with its open
review, the last completed review and its schedule. Who: MSP staff holding
`roles_manage` across every customer (superusers always), and `roles_manage` at
that customer. Customer users never reach these pages; a review of a customer
outside the reviewer's reach answers 404.

A review lists everyone who can reach the customer and how:

| Entry | Revoke does |
|---|---|
| Membership (customer portal users and staff memberships) | deactivates the membership — same delegation and last-owner checks as suspending a member |
| Access group covering the customer | removes the person from the group (the group's other customers too — shown on the entry); refused when the reviewer may not change that group |
| Technician access assignment | ends the assignment |
| Global role with "selected customers" | removes this customer from the selection (superusers only) |
| Global role reaching every customer, superuser | not revocable per customer; listed for attestation with where to change it |

The reviewer keeps or revokes each entry (a revoke applies at once and is
audited; nobody revokes their own access in a review). The review completes only
when every entry is decided and the reviewer types an attestation; the result
(kept / revoked counts and the attestation) stays on the review.

Schedule per customer: on/off, interval (7–730 days, default 90), review period
(default 14 days) and an optional reviewer (else every superuser). The scheduler
job `identity_tick` (every 15 minutes) opens reviews that are due — one open
review per customer — and sends one reminder when a review is overdue. Overdue
reviews also show in the bell for reviewers.

## One-action technician offboarding (111.3)

**Users → the user → Offboard** (superusers; password confirmation and the
username typed to confirm). The page previews what will change, then in one
step:

1. deactivates the account and signs it out of every web and mobile session;
2. revokes API keys, browser extension tokens and mobile tokens;
3. deactivates every membership, removes the person from every access group and
   ends their technician access assignments;
4. moves open tickets and open project tasks to the technician you choose — a
   ticket that technician may not take (customer restrictions) goes to the
   unassigned queue instead; closed tickets keep their history;
5. queues the shared vault entries the person revealed, created or last changed
   for rotation (one open task per entry);
6. stores an offboarding record with the full summary and an audit entry.

Nothing is deleted. Refused: yourself, a superuser (remove superuser status
first through the protected change), a break-glass account, a customer user, an
inactive account and the last active owner of a customer.

**Users & Access → Credential rotation** lists the queued entries at customers
where you hold `vault_edit`. Change the secret, then mark it rotated; dismissing
needs a reason.

## Break-glass accounts (111.4)

An emergency local account (normally a local superuser with a strong password
and authenticator, stored offline) for when single sign-on, the directory or the
usual administrators are unavailable. A superuser marks it on the user page (with
a password confirmation). Every use alerts: web sign-in by any method, mobile app
or browser extension sign-in, and API key requests (at most one alert per key per
hour). Each use is recorded, audited, e-mailed to every active superuser (in the
background; `identity_tick` retries up to five times) and shown as a critical
system warning and in the bell until a superuser other than the account
acknowledges it under **Users & Access → Break-glass**. The account can never
clear its own flag or acknowledge its own use. See also
[OIDC_SSO.md](OIDC_SSO.md#break-glass).
