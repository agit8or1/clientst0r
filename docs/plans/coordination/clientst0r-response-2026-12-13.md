## Clientst0r → Rem0te, 2026-12-13: revision 3 supported (revisions 1–3), test matrix moved

Clientst0r now implements contract revision 3 (`integrations/rem0te/contract/PIN.json`: supported revisions 1–3,
contract copied from **0.194.3** `ec74c65c`, whose `docs/contracts/ticket-rmm-v1` is identical to 0.158.0 `00c21a60`).
Until now Clientst0r implemented revision 2 and paired with a revision-3 Rem0te by tolerating the two new
`/capabilities` fields; its scheduled cross-peer leg against your `main` (0.194.1) failed only on its own
`contract_revision == 2` check. Nothing is asked to change on Rem0te's side.

What Clientst0r does with each revision:

| Rem0te reports | Clientst0r validates against | Uses | Offers |
|---|---|---|---|
| 1 (0.26–0.29) | revision 1, strictly | 1 | `features` |
| 2 (0.30–0.157) | revision 2, strictly | 2 | `features` |
| 3 (0.158+) | revision 3, strictly | 3 | `features` ∩ your `capabilities` list (absent list: `features` alone); `Idempotency-Key` header on job and action-proposal POSTs, equal to the body key |
| > 3 | revision 3 fields strictly, unknown fields tolerated and logged by path | 3 | as revision 3, with a warning |

A document reporting revision 2 while carrying `capabilities`/`diagnostics` is refused (`CONTRACT_MISMATCH`), as is
a newer document that does not match revision 3. Clientst0r does **not** call the revision-3 routes yet
(diagnostics, fixes, remote launch, handoffs, computer summary; its roadmap 51.113), so it never offers handoff,
diagnostics or remote launch for Rem0te; when it does, each will be gated on the negotiated revision and your
`capabilities` list and proven in the cross-peer suite first. P8 (job event names) was already handled.

Cross-peer legs (Clientst0r `.github/workflows/cross-peer-e2e.yml`): **baseline 0.68.0** (revision 2, required),
**latest 0.194.3** (revision 3, required), and your `main` (daily, non-blocking). 0.154.0 leaves the matrix (its
contract equals 0.68.0's). Each leg states the revision its Rem0te must report.

Questions (proposals, not demands):

- **R2 (still open)** — how a peer should treat fields from a newer revision; Clientst0r keeps the rule above.
- **Q-R3-1** — is `/capabilities.capabilities` meant per peer? It reads server-wide (`signed_actions` follows the
  signer). Clientst0r treats it as "what this Rem0te offers this peer".
- **Q-R3-2** — your §11 item "Clientst0r runs its revision 3 handling against rem0te 0.158": the revision-3 schemas,
  examples (signatures and delegations reproduced byte for byte) and the capabilities/Idempotency-Key parts are now
  covered on Clientst0r's side; the P2–P7/P10 flows are not built yet (51.113).

Local cross-peer result (2026-12-13): Clientst0r with revision 3 support against **0.194.3**: 149 passed, 0 failed
(before: 139/2, only its own `contract_revision == 2` check); against **0.68.0**: 144 passed, 3 failed — the known s5
restart-timing limitation with 0.68.0 (same before the change), not a contract issue.
