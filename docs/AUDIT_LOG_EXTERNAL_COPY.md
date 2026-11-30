# External audit copy

Clientst0r seals every audit log entry into a tamper-evident chain: each entry gets the next sequence number and a
seal (an HMAC over the entry and the seal before it). A changed entry no longer matches its seal and a removed one
leaves a gap, and the daily check reports either as a critical system warning.

The chain lives in the same database as the entries, though. Someone who controls the server (the database *and*
the key in `.env`) could rewrite history and seal it again. The **external copy** closes that gap: every sealed
entry is also sent, in order and with its sequence number and seal, to a destination outside the server that
Clientst0r can add to but not delete from. Compare the copy with the server and a rewrite shows.

**Where:** Settings → Users & Access → **External audit copy** (`/audit/external-copy/`). Superusers only.

## Destinations

| Type | Use it for | What is sent |
|---|---|---|
| **Syslog over TLS** | rsyslog, syslog-ng, Graylog, most SIEM collectors | One RFC 5424 message per entry over TLS (RFC 5425 framing, default port 6514), facility *log audit*. Structured data `[clientst0r@32473 seq="…" mac="…" kid="…"]`; the message is the full entry as JSON. |
| **HTTPS, JSON lines** | Any collector that accepts newline-delimited JSON (a Vector, Fluent Bit or Logstash HTTP input, a custom receiver) | One POST per batch of up to 200 entries, `Content-Type: application/x-ndjson`, `Authorization: Bearer <token>` when a token is set. |
| **HTTPS, Splunk HEC** | Splunk HTTP Event Collector | One POST per batch, each entry as `{"event": …, "sourcetype": "clientst0r-audit-v1"}`, `Authorization: Splunk <token>`. |

Every entry carries `format: "clientst0r-audit-v1"`, `install` (the site's host name), `chain_seq`, `chain_mac`,
`chain_kid` and the entry's fields: time, user, action, object, description, customer, IP address, path, extra
data.

Connections:

- **TLS is required** and the certificate is checked against the system CA store. A collector with a private
  certificate needs its CA pasted into *Extra CA certificate*; host-name checking stays on.
- **HTTPS only** for the HTTP destination. Redirects are not followed.
- **LAN addresses are allowed** (a collector usually lives on the LAN). Cloud metadata and other non-unicast
  addresses are always refused. Loopback and link-local follow `ALLOW_PRIVATE_IP_INTEGRATIONS`.
- **The token is stored encrypted** and never shown again.

## How sending works

- **When it sends:** the scheduler's *Audit Log Seal and Tamper Check* task (every 5 minutes) seals new entries, then
  sends each destination what it hasn't accepted yet. Nothing is sent while a page loads.
- **A new destination** starts at the beginning of the retained audit log, so the copy is complete; a large backlog
  goes out over a few runs, about 30 seconds per run.
- **Timeouts and back-off:** connections time out after 5 seconds and reads after 15. A failing destination waits
  2, 4, 8 … up to 60 minutes before the next try and picks up where it stopped. The others keep sending.
- **Falling behind:** a destination whose oldest waiting entry is more than an hour old is a system warning.
- **Clean-up waits for the copy:** audit log clean-up (Settings → Maintenance, approved by a second administrator)
  only deletes entries every *enabled* destination has accepted.
- **Disabling or removing a destination** is recorded in the audit log, which the other destinations still receive,
  and e-mailed to the other administrators and the recovery contact. What was already sent stays at the destination.
- **Test** sends one message outside the chain (`chain_seq` 0, action `test`) and shows the result.

## Making the destination append-only

Clientst0r only ever adds to the copy, but the destination decides whether anything can be deleted. Give the
Clientst0r sender a write-only identity:

- **rsyslog / syslog-ng:** write to files that the sending side can't reach, rotated and kept by the collector's own
  policy.
- **Splunk:** a HEC token whose index the Clientst0r team cannot delete from (no `can_delete` role).
- **Other collectors:** an ingest-only token, with retention and deletion controlled by someone other than the
  Clientst0r administrators.

## Checking the copy

- **Gaps:** sequence numbers run without holes from the first entry the destination received. A missing number is
  a deleted entry.
- **Changes:** compare the copy with `manage.py audit_chain export --out audit.jsonl.gz` from the server. An entry
  that differs, or a seal that differs, was rewritten after it was sent.
- **Seals:** with the chain key (derived from `APP_MASTER_KEY`), each `chain_mac` can be recomputed from the entry and
  the previous seal, as `audit/chain.py` does.

Related: [Client data protection](CLIENT_DATA_PROTECTION.md) (limitations) and
[Technician access](TECHNICIAN_ACCESS.md) (audit log clean-up approval).
