# Importing from a JSON file

Clientst0r imports one customer's contacts, assets, tickets (with their comments) and
documents from a JSON file in the format described here. Use it for any system that can
export data but has no dedicated importer: write (or script) the export into this format
and upload it under **Data Import → Migration rehearsals → New JSON import**.

The file goes through the same steps as every plan-based importer (roadmap 95.1):

1. **Upload.** The file is checked as a whole (size, valid JSON, `format`, `version`,
   unique ids, references to customers in the file). A file that fails is refused with
   the reason and nothing is kept. Nothing in the file is executed: it is read as data.
2. **Choose the customer.** Pick which customer of the file goes to which Clientst0r
   customer. Only customers you may manage are offered; the customer must already exist.
3. **Review the plan (the dry run).** Every record is shown as create, update, unchanged,
   duplicate, conflict or unavailable. Nothing is written yet. A record with a problem
   (no name, a bad e-mail address or date) is listed as unavailable with the reason and in
   the downloadable error report; the other records are not affected. Fields that are not
   part of the format are listed as skipped on the record.
4. **Map values.** Ticket status, priority and category values of the file are mapped to
   Clientst0r values on the mapping page, with the default shown; a change rebuilds the plan.
5. **Apply.** After the plan is marked reviewed, apply needs a typed confirmation and a
   verified backup from the last 24 hours. Each record is written on its own; one failure
   never stops the rest.
6. **Verify and, if needed, roll back.** The verification report lists every record with
   what it became. Rollback removes only what the import created and keeps (and lists)
   anything edited since.

Uploading the same customer again from the same source name is idempotent: records
imported earlier are matched by their id in the file (unchanged, or updated when the file
changed). Records that already exist in the customer are matched as duplicates instead of
copied: contacts by e-mail address (else by name), assets by serial number (else by name),
documents by title, tickets by `reference` from the same kind of source.

The uploaded file is stored where nothing serves it and deleted as soon as its records are
read. Limits: 50 MB and 200,000 records per file (settings `IMPORT_JSON_MAX_BYTES`,
`IMPORT_JSON_MAX_RECORDS`). The tools are open to superusers, and every upload, refusal,
apply and rollback is in the audit log.

## Format (version 1)

The file is one JSON object, UTF-8:

| Key | Required | Meaning |
| --- | --- | --- |
| `format` | yes | Always `"clientst0r-import"` |
| `version` | yes | `1` |
| `source` | no | Free text: where the data came from |
| `exported_at` | no | Free text, for your records |
| `customers` | yes | Non-empty list of `{"id", "name"}` |
| `contacts`, `assets`, `tickets`, `documents` | no | Lists of records (below) |

Other top-level keys are refused, so a misspelt collection name is caught at upload.

Every record has an `id` (text or number, at most 48 characters, unique within its list)
and, except customers and comments, a `customer_id` naming a customer of the file. Ids
link records: `contact_id` on an asset or ticket, `asset_id` on a ticket. A link to a
record that is neither in the file nor imported earlier is reported as a broken link, and
the record is imported without it. Field values are text, numbers or `true` / `false`;
dates are ISO 8601 date-times (`2026-11-02T09:15:00Z`; without a zone they are taken as UTC).

**contacts**: `first_name`, `last_name` (or `name`, split at the last space), `email`,
`phone`, `title`, `notes`. Needs a name or an e-mail address; an `email` must be valid.

**assets**: `name`, `asset_type` (a Clientst0r asset type such as `desktop`, `laptop`,
`server`, `firewall`, or a word that contains one; anything else becomes `other` and the
original value is kept in the custom fields), `serial_number`, `asset_tag`,
`manufacturer`, `model`, `hostname`, `ip_address`, `mac_address`, `os_name`, `notes`,
`contact_id` (the primary contact). Needs a `name` or a `hostname`. An `ip_address` that
is not an IP address is skipped with a note; a `mac_address` must be a MAC address.

**tickets**: `subject` (required), `description`, `reference` (the ticket number in the
old system; kept on the ticket, a new Clientst0r number is assigned), `status`,
`priority`, `category` (mapped on the mapping page), `created_at`, `resolved_at`,
`closed_at`, `contact_id`, `asset_id`, `assignee_email` (assigned only when exactly one
active technician has that address), and `comments`: a list of
`{"id", "body", "internal", "author_name", "author_email", "created_at"}` (comment ids are
unique within their ticket; `internal: true` stays internal). Imported tickets run no
workflows, notifications or SLA clocks.

**documents**: `title` (required), `body`, `format` (`"markdown"`, the default, or `"html"`).

Not in version 1: locations, passwords, time entries and attachments. Creating customers
that do not exist yet is part of the planned whole-export run (roadmap 95.9).

## Example

```json
{
  "format": "clientst0r-import",
  "version": 1,
  "source": "legacy helpdesk",
  "customers": [{"id": "C1", "name": "Bluebird Dental"}],
  "contacts": [
    {"id": "P1", "customer_id": "C1", "first_name": "Jane", "last_name": "Doe",
     "email": "jane@bluebird.example", "phone": "555-0100", "title": "Office Manager"}
  ],
  "assets": [
    {"id": "A1", "customer_id": "C1", "name": "BB-FRONTDESK", "asset_type": "desktop",
     "serial_number": "SN-1", "ip_address": "10.1.0.21", "contact_id": "P1"}
  ],
  "tickets": [
    {"id": "T1", "customer_id": "C1", "reference": "HD-1001", "subject": "Printer offline",
     "description": "Front desk printer shows offline.", "status": "Open", "priority": "High",
     "category": "Hardware", "created_at": "2026-11-02T09:15:00Z",
     "contact_id": "P1", "asset_id": "A1",
     "comments": [
       {"id": "1", "body": "Restarted the spooler.", "internal": true,
        "author_name": "Tess Tech", "created_at": "2026-11-02T09:40:00Z"}
     ]}
  ],
  "documents": [
    {"id": "D1", "customer_id": "C1", "title": "Backup runbook",
     "body": "# Backups\n\nNightly at 2am.", "format": "markdown"}
  ]
}
```

The importer and its checks: `imports/services/json_import.py` (file checks) and
`imports/migration/json_source.py` (records); tests in `imports/tests_json_import.py`.
