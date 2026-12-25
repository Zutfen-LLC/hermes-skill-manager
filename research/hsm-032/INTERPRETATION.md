# HSM-032 authoritative interpretation (FIX1)

This supersedes the *interpretation* in `experiment/RESULTS.md` and `experiment/REVIEW.md`. It changes no
preregistered rule, threshold, response or result; those files are kept byte for byte.

## Dispositions

| Question | Disposition |
|---|---|
| Historical computed disposition (preregistered rule) | `GO_SEMANTIC_RESEARCH` |
| Incremental model value demonstrated by #32 | `NOT_DEMONSTRATED` |
| Current production implementation | `NO-GO` |
| Hybrid deterministic + targeted-inference architecture | `UNQUALIFIED`; follow-up #34 |

`NOT_DEMONSTRATED` is about this experiment. It is **not** a finding that inference adds nothing, and **not** a
NO-GO on the combined architecture, which #32 did not test.

## Why

- **B1.** The existing validator admits only blocks deterministic HSM may already relocate, which limited B1's
  opportunity to improve on it. The strict form refused 10/10 (721 of 855 pass-1 selections were inadmissible and
  the prompt did not say which were admissible). The filtered form matched the deterministic baseline
  (11,225 characters).
- **B2.** Research-only placement moved 135,920 characters off the common path with six behavioral failures. A
  post hoc model-free heading rule moved 136,271 and chose the same blocks on 9/10 skills; on the tenth it moved
  a standing rule that the model kept. **That comparator was never behaviorally qualified**, so it shows neither
  equivalence to nor superiority over the model. Fixture headings also reveal block class.
- **C.** All 27 successful deletions were mechanically recognizable: 8 exact duplicates and 19 copies with a
  restating lead-in. Only one of four useful candidates beat deterministic HSM by the 1% margin. The
  preregistered rule counted useful C candidates without requiring that, which is how it computed
  `GO_SEMANTIC_RESEARCH`.
- **Retrieval.** All six B2 failures were answers of `NOT_STATED` for moved text (in five the right file was not
  loaded; in one it was). Descriptive retrieval pointers need their own evaluation; that the generic pointer
  caused the failures is untested.
- **Isolation of the variable.** #32 compared the model with current HSM, not with a stronger deterministic
  preprocessor, so it did not adequately isolate what inference contributes after mechanical work is done.

## Post hoc corrected grading (F02)

The frozen grader searches for the expected value anywhere in an answer, so "not 35, it is 50" passes, and the
frozen usefulness rule passes a candidate with no applicable tasks. `corrected/` requires the whole answer to
match an accepted form, fails missing and malformed answers, and requires coverage (every protected task and at
least 75% of substantive tasks) before a candidate counts as useful.

On the retained 276 answers: 260 correct, 16 incorrect, 0 changed answer classifications, 0 changed candidate
classifications. Useful counts stay A 6, B1 0, B1-filtered 6, B2 5, B2-unguarded 5, C 4. The interpretation
above is therefore unaffected by the grading defects.

Limits: the accepted forms were written after the answers had been seen, by the same controller, so "no change"
is a check on these answers, not an independent validation of the key. One fixture answer-key defect was found:
`s04` q6 has two correct incidents (#53 and #108) and the frozen key lists only 53. The retained answer
"#53 and #108." passes under both graders; without the documented key correction the strict rule would mark it
unrecognized.

## Direction for #34 (not started)

```
deterministic segmentation, protection, duplicate detection, candidate generation
  -> targeted inference for unresolved editorial and semantic decisions
  -> deterministic reconstruction, source accounting, invariant verification
  -> independent behavioral qualification
  -> explicit owner review
```

Compare **A** (existing deterministic HSM), **D** (stronger deterministic preprocessing and candidate
generation) and **H** (the identical D pipeline plus inference only for unresolved opportunities). Isolate
semantic reasoning value, exact/normalized redundancy removal, paraphrase versus fact-changing near-duplicates,
conditional relevance, descriptive retrieval pointers, behavioral preservation and actual context loaded.
A benefit must be independently qualified **over D**, not merely over A. #34 owns its design and gates.
