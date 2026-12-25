# Independent review of the research session's results

Written by the bootstrap session after the run. `RESULTS.md` is kept as the research session wrote it.

## Verified
- `FROZEN.sha256` verifies; every listed file predates the first inference call (file mtimes against the broker ledger).
- Broker ledger: 73 dispatched calls (B 20, C 6, eval 47), all HTTP 200, finish `stop`, provider DeepInfra, approved model,
  usage reported; $0.0474; never halted.
- 16 offline harness tests pass inside the sandbox. They are not part of repository CI, and the harness expects `/work` paths.
- All 18 controller requests and all files under `/work` contain no recall block, memory-tool or private-profile markers
  (the only marker hits are strings already present in the product's own tests at `main`).

## Corrections and caveats
1. B2 failures: `RESULTS.md` says the reader had loaded no file or the wrong one. True for five of six. In
   `s08-seed-vault` q6 it loaded `references/background.md`, which contains the answer, and still answered NOT_STATED.
2. B1 strict refusal (10/10) partly reflects the harness: the generation prompt did not tell the model which blocks
   the validator admits, and one inadmissible ID refuses a whole candidate. 721 of 855 selected blocks (pass 1) were
   inadmissible. The filtered variant (B1f) equals arm A in total, so the conclusion "no added value under the current
   validator" stands for this prompt; a prompt listing admissible blocks was not tested.
3. `GO_SEMANTIC_RESEARCH` is the preregistered rule's mechanical output. The rule counted useful arm C candidates
   without requiring them to beat arm A, and none of arm C's drops needed judgment. Reviewer view: no model value was
   demonstrated that justifies an implementation slice; treat any follow-up as a new, separately approved experiment.
