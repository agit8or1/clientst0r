# Rem0te compatibility

Status of the optional Clientst0r ↔ Rem0te integration, from the code on `main` at v3.17.912 (`0c2d64062`) and the
CI results of 2026-12-19/20. Rem0te is never required: every Clientst0r feature works without it
([standalone requirements](ux/STANDALONE_REQUIREMENTS.md)). Protocol changes go through
[`INTEGRATION_COORDINATION.md`](../INTEGRATION_COORDINATION.md); the Rem0te repository is never edited from here.

## Contract and revisions

| Item | Value | Source |
|---|---|---|
| Contract | `ticket-rmm-v1`, Ed25519-signed requests, events and delegations | `integrations/rem0te/contract/` |
| Revisions Clientst0r implements | 1 to 3 (`OLDEST_REVISION`..`IMPLEMENTED_REVISION`) | `integrations/rem0te/schema.py`, `PIN.json` `supported_revisions` |
| Negotiated revision | the lower of the peer's `contract_revision` and 3; a newer peer is accepted for revision-3 fields only (unknown fields logged, never used) | `integrations/rem0te/pairing.py` `negotiated_revision` |
| Vendored contract | copied 2026-12-13 from Rem0te 0.194.3 (`ec74c65c`); revision 3 unchanged since 0.158.0 | `PIN.json` |
| Oldest supported Rem0te | 0.26.0 (revision 1) | `PIN.json` |
| Proposed, inactive | peer-capabilities (P12), timeline inference (P11), ticket create request (P16), security snapshot (P17, revision 7) | `PIN.json` `proposed_inactive` |

## Capabilities used

`pairing.USED_PEER_CAPABILITIES = ('analysis.jobs', 'signed_actions')` and, for a revision-3 peer that lists them,
`REV3_ROUTE_CAPABILITIES = ('rmm_handoff', 'diagnostics_readonly', 'remote_control')`.

| Capability | Clientst0r side | State |
|---|---|---|
| Pairing, business binding, tenant pinning by immutable ids (`org-<pk>`, `tech-<pk>`) | `integrations/rem0te/pairing.py`, `setup.py`, `identity.py` | Shipped; cross-peer s1, s6 |
| Device sync (public API path) | `integrations/providers/rmm/rem0te.py` | Shipped |
| Signed alert events → exactly one ticket, linked back | `integrations/rem0te/alerts.py`, `inbound.py` | Shipped; cross-peer s4 |
| AI analysis jobs (OPTIONAL AI) | `integrations/rem0te/jobs.py` | Shipped; cross-peer s2, s3, s5 |
| Signed catalog-action proposals, approval on Rem0te, result note | `psa_ai/services/rmm_actions.py`, `integrations/rem0te/actions.py` | Shipped; cross-peer s12 |
| Idempotency-Key header (P9) on job and proposal POSTs | `integrations/rem0te/client.py` | Shipped (51.111) |
| Revision-3 handoffs (P7), read-only diagnostics (P2/P3), remote launch (P6) | `integrations/rem0te/routes_r3.py` | Built, tested only against the in-process Rem0te (`psa_ai/tests_rem0te_51.py`, `integrations/tests_rem0te_rev3.py`); setting stays off until a cross-peer scenario passes — 51.113, in progress on another branch |
| Fixes (P4/P5) and computer summary (P10) | — | Not built (51.113) |
| Agit8or Connect pairing (Phase 79) | `agit8or_connect/`, `connect/` | Clientst0r side shipped; Rem0te side (79.6) is Rem0te's work |

Note (audit 2026-12-20): `PIN.json` `revision_3_used.not_used` still lists diagnostics, remote launch and handoffs
as unused. That is true for what is switched on (the setting is off), but the request code exists since 51.113.
Roadmap items 63.11, 63.13 and 63.15 said "blocked on Rem0te contract items not yet shipped"; their inventory
entries now say the contract shipped in 0.158 and the remaining work is counted in 51.113.

## Cross-peer suite

`.github/workflows/cross-peer-e2e.yml` runs `scripts/e2e/cross_peer/run.py` and `remediation_chain.py`: a real
Clientst0r and a real Rem0te build (Postgres, Redis, Rem0te's `rem0te-release` and `rem0te-action-sim`), synthetic
data only.

| Scenario | What it proves |
|---|---|
| s1 pairing | Pairing, negotiated revision per leg (`EXPECT_CONTRACT_REVISION`) |
| s2 analysis | Ticket analysis job round trip |
| s3 private | Staff-only results never reach the customer |
| s4 alert ticket | Alert → exactly one ticket, linked back |
| s5 restart retry | Exactly-once across a Clientst0r restart |
| s6 same PC name | Same computer name in two organizations stays separate |
| s7 revoked | Revoked access refused |
| s8 unavailable | Peer outage: back-off, reconciliation, no local page blocked |
| s9 L1 | L1 technician limits |
| s10 failure reasons | Specific, secret-free failure reasons |
| s11 revision 2 | Revision-2 behaviour kept |
| s12 remediation chain | Alert → ticket → proposal → approval on Rem0te's signer by a distinct approver → execution on a simulated Windows → result note → `alert.resolved` |
| s13 direct mode | Rem0te in direct mode refuses Clientst0r proposals |

| Leg | Rem0te | Revision | Required | Latest result |
|---|---|---|---|---|
| baseline | 0.68.0 `5a43f023` | 2 | yes | success on `0c2d64062` (push 2026-12-19, schedule 2026-12-20) |
| latest | 0.194.3 `ec74c65c` | 3 | yes | success on `0c2d64062` (push 2026-12-19, schedule 2026-12-20) |
| main | Rem0te `main` | any | no (scheduled, reported) | **failure** 2026-12-20 (run 50615717088): 114 passed, 1 failed — s12 crashed: `rem0te_approval enrol` refused the test passkey because the approval signer now asks for a different RP ID than the portal's (`localhost`). A Rem0te-side change to the approval signer's RP ID; the test helper `scripts/e2e/cross_peer/rem0te_approval.mjs` needs to follow it once Rem0te documents it |

## Open differences

| Id | Difference | Owner | Tracker |
|---|---|---|---|
| RC-1 | Scheduled `main` leg fails s12 on the approval signer RP ID (above) | Shared (Rem0te change, Clientst0r test helper) | CP-4.4 |
| RC-2 | Revision-3 routes built but not in the cross-peer suite; setting off | Clientst0r | 51.113 (in progress on another branch) |
| RC-3 | Fixes P4/P5 and computer summary P10 not built | Clientst0r | 51.113 |
| RC-4 | Newer Rem0te monitor kinds (drive free, uptime, updates missing/failed, warranty expiring, agent silent) are not contract kinds; Rem0te does not send them | Rem0te (contract) | 63.16 (future scope), CR-3 |
| RC-5 | R2: how a peer handles fields from a newer revision — unanswered; Clientst0r's interim rule (tolerate and log, never use) stays | Rem0te | INTEGRATION_COORDINATION §13, §16 |
| RC-6 | R3: no documented technician-mapping probe (Clientst0r infers it from a delegated `GET /jobs/{nil uuid}`) | Rem0te | §13 |
| RC-7 | Rem0te HTTP responses are unsigned (results arrive as signed events over TLS) | Rem0te | 117.18 (accepted limitation) |
| RC-8 | Requests R6–R16 (remote-session confirmation events, proposal status events, more catalog actions, ticket state back, structured metrics, AI-free diagnostics, maintenance windows, account and software reads) | Rem0te | §13 table |
| RC-9 | Q-R3-1 (is `capabilities` per peer?) and Q-R3-2 (Clientst0r's revision-3 handling) | Rem0te / Clientst0r | §16 |
| RC-10 | Making the baseline and latest legs required status checks is a branch-protection setting for the owner | Owner | 117.17 |
| RC-11 | Optional peers OPNMGR, m0nitor and Rem0te security findings need an agreed Connect capability | Shared | 119.26 (in progress on another branch) |

## Fault isolation

Outbound calls have bounded timeouts and back-off and stay off page rendering; a down, slow, revoked or incompatible
Rem0te never blocks local pages (`core/tests/test_standalone_peer_unreachable.py`,
`core/tests/test_restore_without_peer.py`, cross-peer s8). Removing the connection keeps local tickets and history
(`integrations/tests_rmm_removal.py`, `integrations/tests_history_kept.py`).
