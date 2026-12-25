# Migrating from ITFlow

Clientst0r moves a service desk over one client at a time from an ITFlow export: the
client's locations, contacts, assets, credentials, documents and contracts, and its
tickets with their replies, worked time and attachments. Every run is a plan you review
before anything is written, and every run can be checked afterwards record by record.

> **Status.** The importer is built and tested against a structured export that uses
> ITFlow's own table and column names (`imports/psa_fixtures.py`). It has **not yet been
> run against a real ITFlow installation**. Until that run is recorded on the roadmap
> (item 95.2), treat a production migration as a rehearsal: run it into a test customer
> first and use the verification report below before you retire ITFlow.

## Why ITFlow is the first source

The first PSA importer had to be proven with a real, reproducible export. ITFlow is open
source, its database schema is published with the code (`db.sql`), its API is documented,
and an installation can be set up and exported locally, so anyone can make a test export
and repeat the migration. Clientst0r also already connects to ITFlow as a PSA provider
(companies, contacts and tickets), so the field meanings are known. Other sources follow
the same framework (roadmap 95.3) and are listed as shipped only after a real-instance or
sandbox run.

## What comes over

| ITFlow | Clientst0r | Notes |
| --- | --- | --- |
| Client | The customer you choose | The customer must exist; it is never renamed or deleted |
| Locations | Locations | Primary flag only if the customer has no primary location yet |
| Contacts | Contacts | Name split into first and last; mobile kept only when there is no phone |
| Assets | Assets | Type, make, model, serial, OS, notes; contact and location linked; status and dates in custom fields |
| Credentials | Vault entries | Values only from a plain-text credentials export (see below); linked to their asset or contact |
| Documents | Documents (HTML) | |
| Contracts | Agreements | Always **draft**, expired or cancelled, never active: activation needs an e-signature and starts billing. No recurring billing is set up |
| Tickets | Tickets | New ticket number; the ITFlow number (for example `TCK-1042`) is kept as the source reference. Status, priority and category mapped (below). Contact, asset and location linked. Created, resolved, closed and first-response times kept |
| Ticket replies | Ticket comments | Internal replies stay internal; client replies keep the sender's name and address |
| Time worked on replies | Time entries | Excluded from billing in the Ready for Billing queue (it was billed in ITFlow); someone with the billing permission can include an entry again |
| Ticket attachments | Ticket attachments | Same file checks as an upload; files attached to an internal reply stay internal |
| Invoices and payments | Imported history (read-only) | Each invoice keeps its ITFlow number, status, lines and payments. It is shown as "Imported history" in its own section of the invoice list and the customer account, and is never sent, reminded, paid, credited, voided, edited, pushed to accounting or counted in revenue, balances or aging. Amounts appear in the money totals so you can reconcile them |
| Client-level files | Not imported | Listed with the reason (Clientst0r keeps files on a record) |
| Archived records | Not imported by default | Switch "Archived records" to import on the mapping page |

Imported tickets do not start workflows, notifications, routing, SLA clocks or customer
surveys: they are history. Technicians are matched by e-mail address: when exactly one active
Clientst0r technician has the ITFlow user's address, the ticket is assigned to them and their time
entries are recorded as theirs. Otherwise the ticket stays unassigned, the plan says why, and the
technician's name stays on their replies and time entries. Add the technicians in Clientst0r with the
same e-mail addresses before you build the plan.

## Making the export bundle

The bundle is a ZIP file:

```
manifest.json            {"format": "itflow", "credentials": "plaintext" | "encrypted"}
tables/clients.tsv       one file per table: .tsv, .csv or .json
tables/contacts.tsv
...
uploads/...              ITFlow's uploads folder, as it is on the server
```

Tables read: `clients`, `locations`, `contacts`, `assets`, `credentials`, `documents`,
`contracts`, `tickets`, `ticket_statuses`, `ticket_replies`, `ticket_attachments`, `files`,
`invoices`, `payments`, `users`. Missing tables are reported as missing, not guessed.
Column names are ITFlow's own (`client_id`, `ticket_subject`, ...). A `.json` table can be a
list of rows or the ITFlow API response (`{"success": "True", "count": ..., "data": [...]}`).

On the ITFlow server, from a shell that can read the database:

```bash
mkdir -p itflow-export/tables
for t in clients locations contacts assets credentials documents contracts tickets \
         ticket_statuses ticket_replies ticket_attachments files invoices payments users; do
  mariadb --batch -e "SELECT * FROM $t" itflow > "itflow-export/tables/$t.tsv"
done
cp -r /var/www/itflow/uploads itflow-export/uploads
echo '{"format": "itflow", "credentials": "encrypted"}' > itflow-export/manifest.json
(cd itflow-export && zip -r ../itflow-export.zip .)
```

(Adjust the database name and the ITFlow path.) `mariadb --batch` output (tab separated,
`NULL` for empty values) is read as is.

**Credentials.** In the database, ITFlow stores credential passwords encrypted with its
own master key. With `"credentials": "encrypted"` they are listed as not imported, with the
reason. To bring the values over, export the credentials table already decrypted (for
example from ITFlow's API with a key that may decrypt credentials) as
`tables/credentials.json` and set `"credentials": "plaintext"`. The values are encrypted
into Clientst0r's staging as soon as the bundle is read, and the uploaded bundle is deleted
then. Keep the bundle file itself somewhere safe, or delete it, once the migration is done.

## Running a migration

Administrators only (superusers), like every import. Everything is audit-logged.

1. **Settings → Maintenance → Data Import → Migration rehearsals → New PSA migration.** Upload the bundle and
   name the source installation (for example `itflow.example.com`). Use the same name for
   every later run from that installation: it is how records imported earlier are
   recognised.
2. **Choose the client** in the export and the Clientst0r customer it goes to.
3. The export is read in the background and a **plan** is built: per type, what would be
   created, updated, left unchanged, matched to an existing record, skipped as a conflict,
   or cannot be imported and why. Nothing is written yet (this is the dry run).
4. **Mapping.** Each ITFlow ticket status, priority and category, the queue, contract type
   and status, and archived records, start on a default you can change. A change rebuilds
   the plan from what was already read, so you see its effect before applying. Individual
   records can be corrected, skipped, created as new or mapped to an existing record from
   the sample records page.
5. **Mark reviewed.** The plan and the data it was built from are frozen.
6. **Apply.** You confirm by typing APPLY, and a verified backup from the last 24 hours is
   required: a backup taken with `python manage.py upgrade_backup --reason pre-import`
   (verified by restoring it into a scratch database), or an off-host backup whose restore
   check passed. Apply writes exactly the frozen plan. A record that fails is listed in
   the error report and the rest continue.
7. **Verify** (below).

Running the same export (or a newer one) again only creates what is new and updates
what changed in ITFlow; a record edited in Clientst0r since the import is shown as a
conflict, never overwritten.

### Duplicates

Before creating anything the plan looks for the record in the customer: contacts by email
(or name), assets by serial (or name), locations, documents and contracts by name,
credentials by title and username, tickets by their ITFlow reference, and comments, time
and attachments on the same ticket. One match is mapped instead of duplicated; several
matches are a conflict for you to decide.

### Rolling back

**Roll back** (typed confirmation and the same backup check) removes only the records
this migration created and restores fields it updated. Records that existed before the
migration are never deleted. Records edited after the import, or that other data now
uses (for example a ticket that received a new comment), are kept, shown on the
confirmation page and listed in the import log.

## Verifying what came over

Open **Verify what came over** on the migration:

- **Counts per type**: records in the export, imported (and of those, matched to records
  that already existed), already imported earlier, skipped, failed, could not be imported,
  and how many are found in Clientst0r right now through their source IDs. A type is
  marked complete when nothing failed and everything expected is found.
- **Time and money totals**: minutes of worked time in the export, imported and in
  Clientst0r now; invoice amounts and payments received, in the export and in the imported
  history (never counted as revenue or receivables).
- **Spot checks**: a sample of records per type, each with its ITFlow ID and a link to
  the record it became. Open a few of each and compare them with ITFlow.
- **Not imported**: every record that did not come over, with the reason (archived,
  failed with the error, missing from the export, not supported, conflict). Download it as
  CSV, together with the error report and the full reconciliation report (JSON, CSV).

![Verify what came over](images/migration/verify-full-default-1280.png)

Other steps: [upload](images/migration/psa-upload-default-1280.png),
[choose the client](images/migration/psa-client-default-1280.png),
[plan](images/migration/plan-default-1280.png),
[mapping](images/migration/mapping-default-1280.png),
[apply confirmation with the backup check](images/migration/apply-confirm-default-1280.png),
[rollback confirmation](images/migration/rollback-confirm-default-1280.png).
The screenshots come from `scripts/ux/migration_acceptance.py` on a demo copy.

Recommended before retiring ITFlow: the counts match your expectations for every type,
the failed column is zero (or each failure is understood), the minutes match, and the spot
checks open the right records with the right contact, asset, comments and attachments.

## Limits

- One client per migration; a whole-export run across all clients is planned (95.9).
- Invoices and payments come over as read-only history only (95.8): to bill again, create a new invoice in Clientst0r.
- Imported open tickets have no SLA due dates (they were not running in Clientst0r).
- Technicians are matched by e-mail address only; customer (portal) users are never matched.
