# HSM-034 E0 D1 incident record (authorization-boundary)

Lifecycle: `hsm-034-e0-d1-20261225` (FAILED, preserved).
Corrected by E0-FIX1 (`hsm-034-e0-fix1`); see `ADMISSION.md` §E0-FIX1.

## What happened

During D1 sandbox qualification on host `hermes`, the offline suite
ran with its live broker running and with the committed Phase E
authorization receipt present. The frozen gate test
`test_no_dispatch_without_authorization` constructs a broker with no
fake transport expecting `authorization_receipt()` to raise
`PermissionError`. With a valid receipt committed, the frozen check
passes instead: the test wrote the one-send marker, called the
loopback broker (`http://127.0.0.1:8811/experiment/chat`), and the
broker forwarded one synthetic-fixture request to OpenRouter.

| Field | Value |
|---|---|
| Request ID | `H.t01` |
| Generation ID | `gen-1798177058-tGv7xAV5hgwiMPqDRXI0` |
| Input tokens | 7 |
| Output tokens | 23 |
| Settled spend | $0.000007448 |
| Payload classification | synthetic unit-test fixture |
| Private-content exposure | none reported |

Root cause: the frozen harness treats receipt presence as dispatch
authority on the client path, and the frozen broker forwards
whenever called. Offline verification relied on temporarily hiding
`AUTHORIZATION.json` (in `verify.py`), which does not hold when
suites run against a live broker with the receipt present. The
mock-endpoint RED reproduction in `test_offline_guard.py`
(unguarded valid-receipt call reaches the loopback transport URL
and writes the marker) proves the mechanism without any real
network use.

## Evidence preservation (no modification)

- Original D1 broker ledger, raw response, request identity, and
  lifecycle conclusion are preserved without modification on host
  `hermes`. The ledger is never reset; `H.t01` is never reclaimed
  or re-sent; D1 is not treated as successful.
- Hermes-side hashes/totals (ledger SHA-256, response SHA-256,
  halted state, stopped-broker confirmation) are recorded from the
  read-only inventory in the FIX1 lifecycle report on #34. Until
  that inventory is reconciled, totals above are the incident
  report values; remaining cumulative ceiling is $0.249992552
  subject to that reconciliation.
- The accidental response is excluded from all experimental
  observations and results. It is charged against the original
  $0.25 authorization (cumulative accounting in
  `RECOVERY_CAMPAIGN.json`); no ceiling is silently increased.

## Disposition

- This authorization-boundary incident is recorded separately and
  left OPEN. All pre-existing privacy incidents remain OPEN and
  untouched.
- Phase E experimental dispatch remains blocked. No replacement
  dispatch is authorized by FIX1; the proposed recovery campaign
  (`hsm-034-e0-rec01`) requires explicit owner authorization via
  `DISPATCH_ADMISSION.json` after successful requalification.
- Brokers from D1 were stopped; FIX1 qualification runs only the
  non-forwarding qualification-mode launcher against a scratch
  ledger and must prove $0 additional spend.
