# Cryptographic Security API (version 1)

**Beta.** The module and this API are a beta. Until the beta ends, fields may still be renamed, removed or change their
meaning, so check the [changelog](../CHANGELOG.md) before you update. After the beta, fields are only ever added within
version 1.

Base address: `/api/crypto-security/v1/`. `GET` on the base address lists the resources and their fields.

## Access

1. Switch the module on, and the customer.
2. Create an API key (Settings → API keys), limited to the resource **Cryptographic Security**, with read or write access.
   A key without a resource limit is refused.
3. Send it as `Authorization: Bearer <key>`.

Each answer needs the permission that the same page in the application needs, held by the owner of the key at that customer.
A customer you may not read answers 404, like one that doesn't exist. Limits: 600 requests an hour per key, and 12
assessments.

## Read

| Address | What it returns |
|---|---|
| `customers/` | customers this key may read |
| `customers/<id>/summary/` | readiness, coverage, policy and open findings |
| `customers/<id>/readiness/` | readiness place by place, with the asset |
| `customers/<id>/inventory/`, `evidence/` | records in use; everything that was seen |
| `customers/<id>/cbom/` | cryptographic bill of materials, CycloneDX 1.6 |
| `customers/<id>/findings/`, `exceptions/`, `authorizations/`, `assessments/` | as in the application |
| `customers/<id>/plans/`, `remediation/`, `questions/`, `schedules/` | plans, tickets, questions to the customer, report schedules |
| `customers/<id>/reports/`, `reports/<id>/` | stored reports; one report with its content |
| `customers/<id>/audit/` | audit entries of this module |
| `policies/`, `vendors/`, `templates/`, `settings/` | of the installation; settings are read only |

Lists take `page` and `page_size` (at most 200) and answer `{"page", "page_size", "more", "results"}`.

## Hand in inventory records

`POST customers/<id>/evidence/` with at most 500 records and 1 MB:

```json
{"dry_run": false,
 "records": [{"asset": "fw-1", "category": "vpn", "component": "Site-to-site VPN", "protocol": "IKEv2",
              "algorithm": "ML-KEM-768", "purpose": "key_establishment", "state": "enabled"}]}
```

The records are treated like a file import. They need an approved authorization for *File import*, and each one is checked
against it. The answer counts what was created, updated, unchanged and refused, with the reason. Sending the same records
again changes only their date, so repeating a request is safe. With `dry_run` nothing is stored. Records with key material
are refused as a whole.

`POST customers/<id>/assess/` assesses the customer now.

## Errors

`{"error": {"code": "…", "message": "…"}}` with status 400, 401, 403, 404, 409, 413 or 429. Every answer carries
`X-Request-ID`.

## What the API can't do

Approving an authorization, an exception, a policy or a plan, publishing a report and changing settings stay in the
application, where a person confirms them. The API never scans, connects to an address you give it, or runs a command.
