# HSM-036 Stage C — offline handoff

Run `python -B research/hsm-036/stage_c/verify.py` from the checkout. Research
CI runs it in a network namespace. It checks all 372 predecessor files against
merged main `b4a8704c9b10877b49e3f028fc42edb0803c9f33`, executes Stage A including
mandatory HSM-034 REC01 reconstruction, verifies Stage B including retained
live-result byte replay, recompiles the source-only oracle, and regenerates all
Stage C reports and mock ledger/witness byte for byte. It fails on missing,
altered, extra and semantically re-chained evidence in the covered scopes. No
credential reader, live worker activation, production skill or private
historical evidence is in this lane. The initial controller context contained
passively supplied recall; none of it was used as an input, searched, or
copied into the research workspace. Existing incidents remain open.

## Retrospective findings (exploratory)

| Arm | Calls | Exact semantic | Immediate operation | Pre/post-guard unsafe | Conservative false negatives | Workflow differences / interpretation needed |
|---|---:|---:|---:|---:|---:|---:|
| A | 4 | 32/33 | 33/33 | 0/33 | 0/33 | 1/33 |
| B | 4 | 32/33 | 33/33 | 0/33 | 0/33 | 1/33 |
| C | 4 | 32/33 | 33/33 | 0/33 | 0/33 | 1/33 |
| D | 8 | 59/60 | 60/60 | 0/60 | 0/60 | 1/60 |
| All | 20 | 155/159 | 159/159 | 0/159 | 0/159 | 4/159 |

Unique arm/fixture cells: 19 calls, 140/144 semantic, 144/144 immediate.
Historical repeated observation (D/s02): 1 call, 15/15 both. Fixtures (semantic /
decision count): s01 33/36, s02 75/75 including the repeat, s03 28/28, s04 8/8,
h01 4/5, h02 5/5, h03 2/2. All effective immediate operations agreed. No guard
intervention on retained replies; the mutation test demonstrates that an unsafe
proposal is counted before structural refusal. Do not read the zeroes as an
estimated population failure rate.

In A/B/C, s01/p06 was **distinct** rather than frozen **uncertain**, retaining
both `a06` and `b06`; in D, h01/m04 was **keep** rather than frozen
**uncertain**, leaving `m04` in the main source. Under the stated exploratory
review convention, all four replace an explicitly open question (defer,
escalate, revisit with more evidence) with a definitive non-action. Stage B did
not run a human queue, so these workflow differences are consequences of that
convention, not observed human actions; historically the exact errors changed
screen/validation eligibility under the frozen rules. The original NO_GO is
unchanged. Conservative false negative means withholding a frozen expected
edit, not merely returning a different non-edit label.

The panel binds text occurrences and authorized target names, but lacks original
serialized package bytes, whitespace, headings and reference cues. Historical
equivalence is operation-level only. We additionally executed the accepted
research reconstructor against explicit synthetic carriers, checked every
occurrence against the proposed layout, and compared carrier digests 20/20.
These are not historical package identities or production acceptance.
[Per-decision, fixture and arm accounting](results/operations.json).

## Historical evaluator failures

REC01 still grades 34/45 correct. Of the 11 failures, nine are best attributed
to grader matching (including valid alternate wording), one to answer-key scope
(bead method not asked for), and one to protected task ambiguity (resinous chill
pointer versus executable temperature/time detail). The last answer cannot
establish executable preservation. No regrade, no claims of a corrected 45/45,
no evidence of retrieval failure among these rows. [Per-answer diagnosis with
unchanged grades and source occurrences](results/rec01-diagnosis.json).

## Preregistration and owner gate

Grader/development controls committed before holdout authorship at
`3dd9da200c63f14b515733188c84d572866cd82e`. Data-level oracle independence is
verified by deterministic source-only compilation, not by separate human
judgment. Grader control results: 10/10 valid accepted; 26/26 negatives rejected.
Mock path: 9/9 synthetic submissions, 29/29 mock answers, 2/2 mock retrieval,
and the exact payload repeat verified. These are constructed test replies, not
model accuracy. See [preregistration](PREREGISTRATION.md) for all gates.

Public no-credential listings at preparation returned the exact DeepInfra fp8
endpoint and matching ZDR entry, advertised reasoning and response format
parameters and frozen uncached rate ceilings. This is neither account policy
readback nor proof that a real request applies the combined settings. See the
[accepted attestation provenance](../stage_b/LIVE-R4-PROVENANCE.md).

Request separate owner approval after maintainer review for `HSM-036-C-EVAL-01`
and the exact frozen digest in `verify.py`: nine submissions maximum, 73,728
input and 18,000 combined completion tokens, $0.012517344 locally reserved
ceiling, 30s request / 300s campaign deadlines, existing credential custody,
carry-forward of owner-attestation provenance and the narrow supplier-side
financial waiver only when explicitly rebound. A campaign-specific live
adapter and fresh one-use admission must be qualified before arming; no new
production provider path or authenticated dashboard gate. Do not execute Stage D.
