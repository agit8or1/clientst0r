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
