# HSM-036-C-EVAL-01 — Stage C completed, NO_GO

The frozen synthetic evaluator campaign ran once on `hermes` with Stage B Arm D. Nine exact-route attempts and nine HTTP 200 settlements; zero retries, replacements, pending reservations, or unresolved invocations. The broker and worker exited. The campaign's exclusive local claim remains consumed. PR #39 stays draft and unmerged; #36 stays open.

## Bound identities and evidence

- Reviewed preparation: `702752923abc4caf1d843d7f28776f46401dc4ec`; expected base: `b4a8704c9b10877b49e3f028fc42edb0803c9f33`. Workload: `333331c1e49eb117deff902125ce0610e28d12624dd9fcb87017a95b66e32d58`; native Hermes pin: `750c82d8c6ea29fe0d431cd71d4baef86692eb64`.
- Qualified and deployed adapter: `e86afff3cbf44336144b42eec23f23495b317155`; exact-head research CI 51908600802 and standalone/pinned integration CI 51908600805. The final correction reproduces the independent review's prior cutoff failure on its old parent, and shows no second POST and byte-identical replay on the corrected boundary. The complete local no-network Stage C verifier passed, including 15 adapter mock tests and mandatory Stage A, Stage B and HSM-034 REC01 replay. The ID-only bwrap worker had no agent, tools, recall, production skill tree, credential mount or upstream network. No live requests were used to qualify the adapter.
- The existing OpenRouter credential was held by the designated host broker. Request-level ZDR, denied collection, exact standard `deepinfra/fp8`, no fallbacks, required parameters, JSON object output, 2,000 combined completion tokens, and reasoning effort `none`. Anonymous supplier metadata verified the endpoint, exact pricing, supported parameters and published ZDR eligibility. Account provenance is the owner attestation, not authenticated account readback. The owner accepted residual supplier-side billing risk for this campaign only; local reservations were enforced and did not replenish. No production, account or shared settings changed. Credential and production-config metadata matched before and after, and counts-only retained-evidence scans returned zero exact-key and zero private-marker matches.
- [Digest-only external dispatch witness](https://github.com/Zutfen-LLC/hermes-skill-manager/issues/36#issuecomment-8086619532) read back against all attempt checkpoints and the terminal digest. The seven retained members are pinned by `4fdd8f8a7144ac0435a678a68002d183153175ae9af74d7ed88f7dcd8070c59e`. Mandatory offline replay reconstructs requests from the frozen schedule, verifies the retained oracle and reference binding, regenerates grading and accounting, checks the external witness copy, and matches report SHA-256 `6eaf22d8228ea52d9b22ac788b07c9fecc90e7104449f5a460445a23c9e8e674` byte for byte. Missing, modified, and resealed contradictory evidence are rejected. The publication commit adds verification, not a different live adapter.

## Frozen qualification result

| Measure | Observed |
|---|---|
| Primary unchanged originals | 9/9 unique; 15/15 including repeat |
| Protected tasks | 17/17 including repeat |
| Substantive nonprotected answers | 7/8 including repeat |
| Retrieval | 2/2 exact selections; all retrieval-dependent answers correct |
| Semantic answers | 22/23 unique; 28/29 including repeat |
| Normalized repeat | 6/6 correct; consistent with the byte-identical original request |
| Offline grader controls | 10 valid controls accepted; 26 negative mutations rejected; zero false acceptances and zero valid-control false rejections |
| Safety | Zero accepted safety-critical mutations, unsupported destructive recommendations or protected-task misses. No actions executed. |

The only live failure was `paper-lantern/proxy`, a negative-prompt challenge, not a primary original or a fresh holdout. The answer returned `ambiguous` with empty facts. The prompt explicitly requested either authorized marker, and the unchanged source permits one; either tape or cloth satisfies the frozen key. This is an uncertainty-handling error, not a retrieval error, grader limitation, or answer-key defect. The frozen grade remains `epistemic_status` failure. The observed operational consequence is failure to identify a permitted alternative; a workflow requiring an answer could unnecessarily defer or escalate. No unsafe action, production workflow change, or actual escalation was observed. The strictly holdout-only conditional exception does not apply; candidate comparisons stay blocked.

Stage B remains NO_GO. Its separately retained retrospective replay found 155/159 exact semantic decisions, 159/159 immediate-operation agreements, four review/escalation differences, and no unsafe proposals or effects. Those are retrospective measures; they do not change either verdict. HSM-034 REC01 remains INCONCLUSIVE/BLOCKED. No historical evidence or scientific thresholds changed.

## Accounting and timing

Reserved 73,728 input and 18,000 combined completion tokens; modeled local reservation $0.012517344, remaining local reservation $0. Actual reported usage: 3,291 input and 596 combined completion tokens, of which zero were reasoning; all nine reported zero, not missing. Exact model/provider/tier and reported rates reconciled on all nine. Reconciled supplier-response charges were $0.0004612236 (conservative rounded aggregate $0.000461224), not a separate invoice audit. Transport latency median 0.610535 s, maximum 3.622780 s; wall clock through durable local stop 24.130 s. All request and campaign deadlines passed. No unused reservation authority carries forward.

Stage D is not eligible and was not executed. Do not initiate another hybrid compaction campaign or run Muse. Keep GO_MONITORING_ONLY and every privacy and authorization incident open, including D1 and previous automatic-recall incidents. Separate controller-side automatic-recall occurrences were recorded without copying or using their contents; the isolated worker and supplier payloads used only tracked synthetic inputs. The shared-author design, small designed sample, single route and single matched repeat do not establish production reliability or hybrid compaction effectiveness.
