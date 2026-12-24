# Phone system integration (Phase 99)

Status: in development on `dev/telephony` (owner go-ahead 2026-12-24). Off by default. Nothing in this document
is verified against a live provider account: every provider interaction is covered by mocked tests only.

Clientst0r connects to a phone provider or PBX the MSP already runs. It never carries call audio, never routes
calls, never stores recordings and never bills a call. It receives call events, matches the caller to a contact or
customer by number, keeps a call log on contacts, customers and tickets, and can ask the provider to start a call
from the technician's own phone.

## 1. Audit before building (2026-12-24)

`grep -rn "phone\|pbx\|telephony\|voip\|sip" --include=*.py -l` (excluding `venv/`) found:

- **Phone-system documentation only** — `customer360/models/phone.py`, `views_phone.py`, `forms_phone.py`,
  `phone.py` and migrations 0013 / 0017 document a customer's phone system (carrier, numbers, emergency calling).
  It records facts about the customer's telephony; it does not talk to any provider. Unchanged by this work.
- Free-text phone fields: `assets.Contact.phone`, `core.Organization.phone` / `primary_contact_phone`,
  `accounts` profile phone, CRM lead phone. Used read-only as matching sources.
- `phonenumbers` 8.13.x, installed through `django-two-factor-auth[phonenumbers]`; now pinned explicitly in
  `requirements.txt` (no new package; the lock already lists 8.13.55).
- No call handling, PBX connection, webhook receiver or click-to-call existed.

## 2. Providers: what is built and why

Only providers with public, documented APIs and webhooks were considered, and only what could be checked against
those documents was built.

| Provider | Status | Basis in the public documentation |
|---|---|---|
| **Twilio Programmable Voice** | Built (mocked tests only) | Webhook security page and the reference validator in the `twilio-python` SDK (signature = Base64 HMAC-SHA1 of URL + sorted parameters with the auth token; our implementation reproduces the SDK's published test vector). Call resource (create a call with `To`, `From`, `Twiml`, `StatusCallback`, `StatusCallbackEvent`; callback parameters `CallSid`, `ParentCallSid`, `CallStatus`, `Direction`, `CallDuration`, `SequenceNumber`, `Timestamp`). TwiML `<Dial callerId>` with `<Number statusCallbackEvent statusCallback>`. |
| **Signed event contract v1** (Clientst0r's own) | Built | Defined here (§5). For a PBX bridge or any middleware that can sign a request. The planned Asterisk / FreePBX bridge (99.2) will post this contract. |
| RingCentral | Planned (99.11) | The webhook guide documents the `Validation-Token` handshake at subscription time; it does not document a per-delivery signature. A verification-token scheme must be confirmed before it is built. |
| 3CX | Planned (99.11) | Call Control API exists for recent versions; edition and licensing requirements for API access are not confirmed. |
| Microsoft Teams Phone (Graph call records) | Planned (99.11), call-log only | Graph documents that a call record is created after a call or meeting ends (kept 30 days), so it cannot drive a live screen pop; suitable later for importing PSTN call logs (`getPstnCalls`). Microsoft 365 tenant work happens on another branch. |
| Asterisk 22 LTS / FreePBX 17 | Planned (99.2) | Through the AMI bridge described in `docs/plans/phases-96-100/99-pbx-integration.md`, posting the signed contract. |

No platform is listed as supported until a live verification is recorded in the integration validation register.

## 3. Data model (`telephony` app, migration `telephony.0001_initial`)

| Model | Purpose |
|---|---|
| `TelephonySettings` | Single row: `enabled` (off), `recording_links_enabled` (off, needs the consent notice acknowledged), click-to-call rate per technician per minute, popup poll interval. |
| `TelephonyConnection` | Provider (`twilio` or `signed`), name, active (off), click-to-call (off), default region for parsing numbers, caller ID number, sealed credentials (`SealedTextField`, the integration credential pattern; Twilio account SID and auth token, optional API key; signed contract HMAC secret), health counters (last event, received, refused, last refusal without payload). |
| `TelephonyExtension` | Which technician answers at which provider address (E.164 number, PBX extension, `sip:` or `client:` address). One per technician per connection. |
| `CallRecord` | One call: provider call id, correlation id (for click-to-call), direction, ranked state, provider outcome, raw from/to, remote party in E.164, technician, requester, match state and candidates, customer, contact, ticket, times, duration, notes, recording link (encrypted, only when recording links are on). |
| `CallEvent` | Each accepted provider event (allow-listed, size-capped fields), unique per connection — the permanent de-duplication key. |
| `PhoneIndex` | Derived E.164 → contact / customer index, rebuilt when telephony is turned on (`manage.py telephony_rebuild_index`) and kept current by signals while it is on. |

Turning telephony off or removing a connection's extensions never deletes calls, tickets or audit records.

## 4. Flows

**Incoming call (screen pop).** Provider event → signature verified → event stored once → call created or
advanced → caller matched by E.164 → the technician whose extension rang sees a small popup (polled every few
seconds while the tab is visible; no worker is held open) with the number, the match, an **Unverified caller**
label and a link to the call page.

**Matching.** Exact E.164 equality only. One contact (or one customer's main number) is a match; several contacts
or several customers are *ambiguous*: every candidate the technician may see is listed and nothing is picked until
the technician chooses. No name, partial-digit or fuzzy matching. A matched number never establishes identity or
authorization.

**Call page.** Confirm the caller, create a ticket (customer's defaults, staff-only, caller ID noted as
unverified) or link an open ticket of the same customer, add notes, and, for a linked ticket, a pre-filled
**time entry draft** that posts to the ticket's existing manual time entry form. Nothing is logged until the
technician submits it, and the entry then follows the normal timesheet approval. Calls are never billed
automatically.

**Click-to-call.** The technician presses the phone button next to a number → server checks: telephony on,
active connection with click-to-call on, an extension mapped to *this* technician, a valid number, the per-minute
limit, an https site URL → call record `requested` → provider asked to ring the technician's own extension and
then dial the number (10 s timeout, never retried, because a retry could ring twice) → state changes only on
provider events. A refused request is `failed`; no answer in time is `unconfirmed`; for Twilio the call is
`connected` only when the dialled leg (child leg) answers — the technician picking up their own phone is `dialing`.

**State machine.** `requested/unconfirmed (0) → dialing (1) → ringing (2) → connected (3) → completed / missed /
failed (4, final)`. Late or out-of-order events never move a call backwards. The end of a call that never
connected is `missed` (inbound) or `failed` (outbound).

## 5. Signed event contract v1

```
POST /telephony/webhooks/<connection id>/
Content-Type: application/json
X-Cst0r-Timestamp: <unix seconds>                       required, within 300 s
X-Cst0r-Signature: sha256=<hex HMAC-SHA256(secret, "<timestamp>." + body)>
{"v": 1, "events": [{"event_id": "uuid", "call_id": "pbx-linked-id", "type": "call.ringing",
                     "occurred_at": "2026-12-24T10:00:00Z", "direction": "inbound",
                     "from": "+15555550123", "to": "+15555550100", "extension": "201",
                     "seq": 3, "duration_s": 42, "outcome": "answered"}]}
```

Types: `call.dialing`, `call.ringing`, `call.answered` (a person answered), `call.ended`, `call.missed`. At most
100 events and 64 KB per request. The secret is generated by Clientst0r, shown once, stored sealed, and can be
rotated (the old one stops working at once).

## 6. Security

- **Authentication:** every delivery is verified by the provider's signature (Twilio auth-token signature; HMAC
  with a mandatory timestamp for the signed contract). The URL carries only the connection id — no secret in a
  URL. Twilio requests signed with a configured shared key are refused (not supported). The account SID in the
  request must match the connection.
- **Replay:** the Twilio `Timestamp` parameter (signed, sent with call-progress events) must be within 300 s
  when present; the signed contract's timestamp is mandatory. The signed material is claimed once
  (`api_access.webhook_guard`), and each event is de-duplicated permanently (`CallEvent` unique key).
- **Rate limits:** per-address throttle before anything is read; per-connection limit after verification
  (`events.ingest_limits`, database-backed); 64 KB body cap. The receiver is the `telephony_webhook` endpoint
  group in Administration → API access, so IP allowlists and refusal logging apply.
- **Isolation:** calls are visible to MSP staff for customers where they hold `tickets_view`, plus their own
  calls; calls with no customer only to their own technician and to users with every-customer reach. Names,
  contacts, candidates and tickets of other customers are never shown ("a customer you do not have access to").
  Customer (portal) users get nothing.
- **Credentials:** sealed in the database, write-only in the form, never logged; telephony credentials are refused
  inside an AI / diagnostic boundary (`vault.ai_boundary`).
- **Outbound calls:** through `core.safe_http.guard_session` (SSRF guard, proxies ignored), bounded timeouts
  (5 s connect, 10 s total), only on the technician's click, never on page render.
- **Audit:** settings, connections, extensions, secret rotation, click-to-call requests, caller confirmation,
  ticket links and ticket creation are written to the audit log without credential values.
- **Recording:** off by default. When on, only an https link to a provider-held recording is kept (encrypted at
  rest); Clientst0r never stores audio. Turning it on requires an administrator to confirm the consent notice:
  recording laws differ by place, and some require every party's consent.

## 7. Setup (Twilio)

1. Administration → Integrations → Phone system: add a Twilio connection (account SID, auth token; optionally an
   API key for click-to-call and the caller ID number). Set the General settings site URL (https).
2. Map each technician to the address Twilio rings for them (their number, `sip:` or `client:` identity).
3. Point call status callbacks at the connection's webhook URL: on the number, or in your call flow's
   `<Number statusCallback>` with events `initiated ringing answered completed`.
4. Turn the connection on, then turn the integration on (this builds the phone index).

## 8. Limitations and planned work

- Live verification against a provider account: not done (99.13 planned).
- Dedicated telephony role keys (`telephony_view_calls`, `telephony_click_to_call`, ...) instead of
  `tickets_view` / `integrations_configure`: planned (99.12).
- Polling of provider call logs to back-fill missed webhooks, missed-call lists, voicemail-to-ticket, callbacks,
  queues and agent status, health alerts through the event layer, retention pruning: planned (99.7–99.9, 99.14).
- Screen pop latency is bounded by polling (a few seconds).
- The production GeoIP allowlist applies to the webhook path like any other web path; providers calling from
  outside allowed countries are refused by the site firewall.
