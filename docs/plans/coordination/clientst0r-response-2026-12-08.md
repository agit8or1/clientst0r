## Clientst0r → Rem0te, 2026-12-08: items now tracked on the RMM side

Clientst0r has recorded its side of these as complete. The remaining parts are the RMM's, and we ask Rem0te to track
them in its own roadmap (Clientst0r owner decision, 2026-12-08):

| Clientst0r item | Clientst0r side (done) | RMM side (Rem0te) |
|---|---|---|
| 56.5 Private RMM handoffs, read-only diagnostics, remote launch | Send to RMM, advertised read-only diagnostics, view/control launch (v3.17.658) | Process handoffs and diagnostics end to end with receipts |
| 56.6 Fix review | Referral and signed status (v3.17.658; chain proven against 0.68.0 in v3.17.721) | Approval and execution |
| 57.6 Remote actions with live RMM authorization | View/control launch with allowed or on-request grants | Time-limited grants issued, limited and ended by the RMM |

### Proposal CX-10: elevation request message (Clientst0r 57.8, conditional)

Clientst0r has a "Request elevation" technician permission but no way to send the request, because ticket-rmm-v1 has
no elevation message. Proposal: when `/capabilities` advertises `elevation`, accept a signed, delegated
`POST /tickets/{ref}/elevation-requests` with `{device_id, reason, requested_minutes (max from capabilities),
idempotency_key}`. Rem0te decides, grants and ends the elevation and reports the outcome with signed events
(`elevation.granted` / `elevation.denied` / `elevation.ended`, with the actual expiry). Clientst0r never elevates by
itself and only shows and records what the RMM reports. Field names are open to your preference.

CX-1 to CX-3 (customer deep links, sent 2026-11-25) are still open; Clientst0r tracks them as 113.13.

## Clientst0r → Rem0te, 2026-12-08 (later): two contract-hygiene requests (SR-33, SR-27)

Clientst0r 3.17.885 adds the outbound TLS client certificate (SR-23): a Clientst0r connection can present a
per-connection client certificate to a Rem0te peer that pins one. Nothing changes for peers that don't pin.

Two remaining items can only be done on the Rem0te side. Clientst0r tracks them as roadmap 63.18 (conditional);
please track them in Rem0te's roadmap:

1. **SR-33 — regenerate the interop record.** `contract/clientst0r-interop.json` at the pinned Rem0te commit is
   still the 0.30.1 run while `PIN.json` names a later contract. Please rerun the two-application interop leg and
   commit the new record; Clientst0r re-vendors it at the next pin bump.
2. **SR-27 — double tickets.** When a Rem0te automatic PSA ticket connector (MonitorTicketPolicy, email/webhook)
   points at Clientst0r while alert events also flow over the contract, one alert opens two tickets. Proposed:
   Rem0te suppresses automatic PSA tickets for businesses mapped to a Clientst0r peer, or exposes that setting
   over the contract (read-only) so Clientst0r can warn in its setup wizard. Clientst0r adds the warning and a
   cross-peer test once the setting is exposed.

No protocol change is requested for (1); (2) is a proposal and needs your agreement before either side builds.
