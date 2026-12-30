# Security Center

The Security Center shows how this installation is set up and where it is weaker than recommended.
Open it at **Administration → Security → Security Center** (`/core/security/center/`). Only superusers can open it.

It is a set of read-only checks over settings, accounts and records that Clientst0r already holds:

* No check changes a setting, an account or a record.
* No check contacts another system. Results stay in the database of this installation.
* The page is not a certification, an audit or a penetration test.

<!-- guide-figure: guide-security-center -->
![The Security Center with numbered callouts on Check everything again, Export JSON, the summary of results and the first check](images/guides/guide-security-center.png "Administration → Security → Security Center.")

1. Check everything again: measures every item now. It changes nothing.
2. Export JSON, next to the printable report. Both are redacted.
3. This installation: how many items need attention, and what each result means.
4. One check: its result in words, what was observed and why it matters. Details and steps holds the rest.
<!-- /guide-figure -->

## Three separate things

| On the page | What it tells you |
|---|---|
| **This installation** and the checks | How this copy of Clientst0r is configured |
| **Evidence about the released product** | Links to public pages about the software. They say nothing about your settings |
| **Health of your customers** | Links to the customer pages. Customer systems are not part of the checks |

## Results

| Result | Meaning |
|---|---|
| Critical | Fix it now. It cannot be covered by an exception |
| Needs attention | Weaker than recommended |
| Unknown | Not measured. Clientst0r cannot see it, the evidence is too old, or the check failed. Never a pass |
| OK | Met the recommendation at the time shown |
| Not applicable | There is nothing to check, for example no API keys |

Open **Details and steps** on an item for its severity, what is affected, when it was checked, what to do, how to
verify the change and how to undo it. Account and connection names appear only there.

**Check again** measures one item, **Check everything again** measures all of them. Stored results are measured again
when the page, the report or the export is opened and a result is older than 24 hours, or after an update.

## What is checked

| Area | Checks |
|---|---|
| Sign-in | Second factor required, set up, and its exceptions; installer password; password, lockout and session limits |
| Privileged accounts and permissions | Number of administrators, unused accounts, disabled accounts with rights, Django admin access, open role findings and access reviews, reach of password reveals |
| API keys and integrations | Unused keys, unrestricted keys, age of integration credentials |
| Exposure and server settings | Unsafe server settings, address and country rules, web server or proxy, restricted system rights |
| Encryption, keys and certificate | Application keys, vault encryption, vault recovery, disk and database encryption, certificate of this site |
| Version, dependencies and scans | Installed version, Python dependencies, operating system updates |
| Backup and restore | Backup to another host, proof that a restore works |
| Audit log and scheduler | Continuity, failed writes, external copy, retention, scheduled tasks |
| Vault access and approvals | Access rules, reveal grants and checkouts, reveal requests, incidents and lockdowns, changes waiting for a second administrator |
| Customer portal and shared links | Unused customer accounts, links that open without signing in |

Limits used by the checks:

* Unused: 90 days for administrators, technicians and API keys, 180 days for customer accounts.
* Integration credentials: 365 days since the connection was created or its credential was last changed. Changes are
  read from the audit log, so a change made before the retained log is not known.
* Scans older than 14 days and certificate results older than 2 days count as unknown.
* A restore check counts for 90 days.

### What Clientst0r cannot see

Disk and database encryption, the web server or proxy, network firewalls, and backups made by other means always show
as unknown. Check them yourself. You can record what you found as an exception with an end date; the result stays
unknown, and the item comes back when the exception ends.

The certificate is read from a website monitor of this site's own address. Without such a monitor it is unknown.

## Exceptions

An exception accepts one result for a limited time. It needs:

* a reason of at least 10 characters (do not write secrets into it),
* an owner, who must be an active superuser,
* an end, at most 180 days away.

The result itself does not change; it only stops counting as open. An exception stops counting when it reaches its
end, when someone ends it, when its owner is no longer an active superuser, or when the result becomes critical.
Every exception stays in the list at the bottom of the page.

These exceptions are separate from the items set aside in the install readiness list on the settings page.

## Report and export

**Printable report** opens a page to print or save as PDF. **Export JSON** downloads the same content for other tools.
Both are always redacted: they hold version, source revision if known, scope, results, times, exceptions and
limitations. They leave out user names, e-mail addresses, host names, IP addresses, paths, connection names and the
text and owner of exceptions.

You can hand the report to a customer or an insurer as a description of the configuration. It states itself that it
certifies nothing.

The JSON has `schemaVersion` 1. Each entry in `checks` has `id`, `area`, `title`, `severity`, `state` (`ok`,
`attention`, `critical`, `unknown`, `not_applicable`), `affectedScope`, `observed`, `reason`, `checkedAt`,
`recommendedSteps`, `verification`, `rollback` and `coveredByException`.

## Audit log

Opening the page, checking again, opening the report, exporting, and recording or ending an exception each write an
audit entry (object type `security_center`). The entries hold no results and no exception text. If the audit log
cannot be written, the report, the export and exception changes are refused.

## Updates

The Security Center reports the installed version and the latest scans. It never installs anything. Updates stay on
**Settings → Updates** and on the scanner pages, with their own checks.
