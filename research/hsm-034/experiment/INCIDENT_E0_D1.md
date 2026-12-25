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
- Hermes-side verification (read-only inventory, host `hermes`,
  2026-12-25): ledger
  `broker-state-034/ledger.jsonl` SHA-256
  `5f1cd858f2db32459d03004263930a8346330772f437d0ae9d4e1198316af9cd`
  (2 lines; reserve superseded by settle at 7 in / 23 out /
  $0.000007448; no halt); response `responses/H.t01.json` SHA-256
  `c749f61425118b90ff45a0e1d792b647aedfacc23192d7579755fc96469e4746`
  (HTTP 200, exact approved model/provider, content
  `{"messages":[{"role":"user","content":"Hello"}]}` — synthetic
  fixture echo); lifecycle conclusion `run/incident-D1.md`
  SHA-256 `ee6fd952104703890d2211d6475da70cf2af53db0631eb7df486f2cd7462f762`
  (registry manifest concluded FAILED); no broker process running;
  production metadata unchanged. Totals reconcile exactly with the
  table above; remaining cumulative ceiling $0.249992552.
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

## FIX1 requalification outcome (host `hermes`, head `d12247a`)

Confirmed success, $0 additional spend, environment left
`QUALIFIED_NOT_ARMED` (qualification broker stopped by PID,
ps-verified absent; no admission file):

- Identities exact: checkout `d12247a…` clean, native pin
  `750c82d8…` clean, `FROZEN.sha256` `774dcec1…`, frozen
  `broker.py` `7e7d0faa…` (checkout, host copy, `/work` copy).
- D1 evidence byte-identical before/after (ledger/response/
  incident hashes above; totals 1 call, 7/23, $0.000007448).
- Guarded suites in-sandbox, receipt PRESENT (receipt hash
  `ad13ab90…` unchanged, never renamed): harness 17, execute 21,
  offline-guard 10, recovery/admission 8, broker034 7, arming034 4;
  frozen + report-replay checks `[]`. Receipt ABSENT (throwaway
  copy only): harness 17 passed.
- Qualification broker (scratch state): status model/provider/
  ceilings exact, spend 0, `armed=false`, `upstream=denied`,
  `state=ISOLATION_QUALIFICATION`; refusal probe HTTP 403
  `broker not armed`, scratch ledger never written. Admission
  absent; `execute.py` exits 2 creating no records.
- Isolation: no Engram vars/surfaces, placeholder-only profile
  env, host-home content unreachable, outbound unreachable,
  loopback broker reachable, `/usr` read-only; production
  metadata (stat-only) identical before/after.

Deviations (observed, hermes report): broker started as tracked
background process (wrapper guard refused `setsid -f` form; same
command/state); `verify.py` copied additively into `/work` and
`report.py` seeded `results/` once for the replay check;
absent-receipt copy rebuilt at repo depth for `harness.ROOT`.
Lifecycle: parent registration `hsm-034-e0-d1-20261225` already
concluded FAILED; FIX1 ran as a fix-pass under it (packet-local
assignment file on hermes), no child registration, concluded
record untouched. A stale duplicate active manifest for the same
run_id remains a registry-side reconcile for the owner.
