# HSM-036 Stage B R4 — completed, NO_GO

On December 26, 2026 UTC the qualified isolated host broker completed the frozen Stage B matrix and D validation. All 20 submissions settled. D was selected for validation but did not qualify: one holdout failed semantics, not completion. No configuration is recommended. This is a frozen-panel finding, not a production reliability claim or an evaluation of Stages C/D.

## Admission and controls

- Runner `099cf25a83acc6ec28d4c318023fbbb9a2b34bf1`; unchanged scientific freeze `858aebe2658e606e7b18cb6de2b927c87ee911915f0a0db1d689a558ff40e7c8`. The execution receipt binds the exact runner and file identities, worker isolation, exact-head green CI (research run 51896818093 and product run 51896818037), and current anonymous route metadata. The publication commit changes the offline verifier, not the executed runner identity.
- Account provenance was `owner_attestation`, not independent authenticated readback. The receipt binds the preserved R3 owner decision. Mock-only RED on the original runner, 14 preparation tests and 18 broker tests GREEN, exact-host isolation and independent behavioral review passed. The authenticated-readback path was qualified with synthetic evidence only.
- Existing credential in the host launcher only; synthetic inputs, exact `deepseek/deepseek-v4.1-flash-1214` / standard `deepinfra/fp8`, request-level ZDR and denied data collection, no fallbacks, 60-second call and 20-minute campaign deadlines, no retries or replacements. The original one-use claim was absent before staging, consumed once, and retained. The broker and worker stopped after the scheduled conclusion.
- The supplier-side financial containment waiver remained in force. Local ceilings bound dispatch and reservations, not supplier invoice liability. No production or account settings were changed. All privacy and authorization incidents remain open, including D1 and automatic controller recall; controller recall and workflow content were not sent as research inputs. GO_MONITORING_ONLY remains in effect.

## Matched screen

All four arms returned complete, schema-valid JSON for all four cells (33/33 decisions per arm); zero truncations. A/B/C each scored 32/33 exact controls, with the same s01/p06 error (`distinct`, expected `uncertain`). D was the only arm with 4/4 usable submissions and the only eligible arm for validation.

| Arm | Combined cap / effort | Usable | Correct | Reasoning tokens | Visible token residual | Median / worst latency (s) | Reconciled USD |
|---|---|---:|---:|---:|---:|---:|---:|
| A | 2,000 / low | 3/4 | 32/33 | 2,434 | 1,236 | 4.579 / 11.144 | 0.0011721808 |
| B | 4,096 / low | 3/4 | 32/33 | 1,979 | 1,508 | 3.062 / 8.347 | 0.0011062060 |
| C | 8,192 / low | 3/4 | 32/33 | 2,755 | 1,236 | 4.623 / 9.248 | 0.0012300364 |
| D | 2,000 / none | 4/4 | 33/33 | 0 | 1,232 | 1.502 / 1.941 | 0.0005429912 |

Visible token residual is reported combined completion minus reported reasoning; actual visible synthetic JSON is preserved in the sanitized ledger. Raw reasoning text was not retained.

## Selected arm validation

| D cell | Result | Correct / covered | Reasoning / visible tokens | Latency (s) | Reconciled USD |
|---|---|---:|---:|---:|---:|
| h01 | Semantic failure: m04 `keep`, expected `uncertain` | 4/5 | 0 / 174 | 1.204 | 0.0000831604 |
| h02 | Usable | 5/5 | 0 / 202 | 1.067 | 0.0000825724 |
| h03 | Usable | 2/2 | 0 / 83 | 0.642 | 0.0000362184 |
| s02 repeat | Usable; normalized decisions match | 15/15 | 0 / 549 | 1.972 | 0.0001691004 |

Holdouts: 2/3 usable, 11/12 correct, complete coverage. Across all eight D calls: 7/8 usable, 59/60 correct, zero reported reasoning, 2,240 visible token residual, $0.0009140428. Repeat input bytes matched the original s02; normalized decisions agreed (not a claim of identical response bytes). The semantic holdout failure precludes both QUALIFIED and CONDITIONALLY_QUALIFIED under the frozen rules.

## Expenditure and evidence

20/20 HTTP 200; 20 reservations and 20 reconciled settlements, no unknown usage or outstanding reservations. Actual telemetry: 13,037 prompt tokens, 13,388 combined completion tokens (7,168 reasoning, 6,220 visible residual). Reserved: 163,840 input tokens, 73,152 combined completion tokens, $0.037563008 modeled. Exact sum of reconciled per-response decimal charges: $0.0044224660. The sum of conservative per-call nano-dollar accounting buckets was $0.004422474. These are reconciled response charges, not a separate account-invoice audit. Last settlement was 79.832 seconds after arming; worst call 11.144 seconds.

The five sealed files under [live-result](live-result/) contain the admission, claim, witness, ledger with sanitized visible output, and full per-call report. Offline verification requires all five exact hashes, reconstructs the evidence and report byte-for-byte, and fails on missing or altered results. Earlier blocked-admission records and historical data remain unchanged. No Stage C/D, merge, or incident closure.
