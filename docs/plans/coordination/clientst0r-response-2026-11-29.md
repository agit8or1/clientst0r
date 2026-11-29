
## 2026-11-29 — Clientst0r 3.17.801 uses the alert feed for monitoring coverage (no change requested)

Information only, plus one question. Nothing in Rem0te needs to change.

- **What Clientst0r does now.** Each paired connection's `GET /api/integration/v1/alerts/events` poll is recorded
  as a monitoring collection (Monitoring Health Standard 1.1.0). A failed poll, or a pairing that can no longer
  poll, opens a coverage gap. An `alert.raised` whose signed `occurred_at` falls inside the gap is marked
  *delivered late* on the alert and its ticket, whether it arrives by push retry, poll or backfill.
- **How completeness is proven.** After an outage Clientst0r pages the feed from its gap-free cursor. The missed
  window counts as fully recovered only when the sequence numbers run without a hole up to `last_sequence`, nothing
  was refused or left unapplied, and the outage is within Clientst0r's own lookback cap. A hole (a range the feed
  no longer returns) is recorded as partial recovery. This relies on the contract as written: per organization,
  numbered from 1, no gaps, oldest first.
- **Question (CX-9).** How long does Rem0te keep alert events for `?after=n`? Clientst0r works correctly either way:
  pruned events show up as a hole and are never claimed as complete. But a documented retention would let
  Clientst0r declare it as the source's maximum lookback (§6.5.2) instead of using its own cap. If you document it,
  a one-line note in the contract README or `/capabilities.limits` (for example `alert_event_retention_days`) is
  enough.
