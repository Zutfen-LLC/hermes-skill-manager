# HSM-036-B-LIVE-R3 — INCONCLUSIVE, pinned runner refused owner-attestation provenance

## Owner decisions and admission disposition

- Existing account security/privacy attestation accepted as an owner statement for this synthetic workload. The owner waived fresh authenticated dashboard inspection and independent verification of the existing key's privacy/logging, routing, guardrails, response plugins, observability and BYOK configuration. None of those account settings was independently reverified in R3.
- The prior owner waiver of independent supplier-side financial containment remains in effect. The $0.10 cap remains a local control, not a supplier invoice guarantee. The frozen upper limits remain 20 submissions, 163,840 reserved input tokens, 97,920 combined completion tokens and $0.044844800 of modeled reservations. No retries or replacement calls.
- This is a non-consumable blocked-admission record. No live admission receipt, one-use claim, live ledger or credential access was created.

## Exact stopping condition

The clean deployed head and draft PR #38 both matched `3169aed98f12682b7a67c06cb212d6dbe476a0d5`. The freeze manifest SHA-256 matched `858aebe2658e606e7b18cb6de2b927c87ee911915f0a0db1d689a558ff40e7c8`; all six members matched. The prior sealed qualification was verified and reused for exact-host isolation. At the fixed host custody path there was no control directory, consumed claim/witness or live evidence. Earlier closeouts recorded zero Stage B dispatches.

The operator accepted the attestation, but the exact executable cannot encode it honestly as admission: `live_broker.initial_evidence` accepts only the frozen account-check structure, and `live_host.validate_reads` specifically requires provenance `authenticated effective OpenRouter settings readback`. Offline tests in a fresh, credential-free and network-denied namespace reproduced both refusals. Even a shape-correct synthetic control with attested provenance was rejected by the host. The authenticated-provenance synthetic positive control passed validation only. Labeling the owner statement as authenticated readback would misstate the evidence; changing either gate would change the qualified runner. The live arm entry point was not invoked.

The pinned anonymous public-route check on December 26, 2026 UTC matched DeepSeek V4.1 Flash 1214 (`deepseek/deepseek-v4.1-flash-1214`), standard DeepInfra/fp8, public ZDR eligibility with `safety_retention:false`, advertised support for the required parameters and the frozen rate ceilings. This is metadata compatibility, not authenticated account readback or measured behavior of a completion. Request-level ZDR, denied data collection, disabled fallbacks and exact post-response identity checks were not relaxed.

## Results and boundary

- Live submissions: **0**. Live prompt/completion/reasoning tokens: **0**. Experimental spend: **$0.00**. No broker was started. No usage or provider responses to reconcile.
- Screening and validation were not run; no arm was scored or recommended. This is an admission failure, not a finding about the model.
- Offline Stage B verification passed 14 preparation and 13 broker tests, including mock ledger/witness/report replay. Live evidence replay was not applicable: there was no live campaign or live evidence to replay.
- An automatic recall recurrence was present in the controller context, not used as experiment evidence or sent to a worker or broker. The controller loaded workflow skills, not production skill content as experiment input. This recurrence and all prior privacy and authorization incidents remain OPEN, including D1.
- No production configuration changes, Muse substitution, Stage C/D, merge or issue closure. GO_MONITORING_ONLY remains unchanged. An attestation-aware admission path would need its own qualified runner identity; the R3 owner decisions do not require another account check or new credential.
