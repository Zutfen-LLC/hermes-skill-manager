# HSM-032 research (not product code)

- Read `INTERPRETATION.md` for the authoritative dispositions.
- `experiment/` is the historical record: frozen method and fixtures, retained responses, original results.
- `corrected/` holds post hoc grading, kept apart from the original measurements.
- `evidence/` holds pinned manifests, the usage ledger and the provider identity excerpt.
- `isolation/` is the research sandbox and egress broker.

## Offline verification

No broker, network or credentials. Needs Python 3.13+ and pytest; takes a few minutes.

    python research/hsm-032/verify.py

It checks the pinned identities (frozen files, every historical file, the product source used), cross-checks all
73 retained responses against send markers, the ledger and the approved model identities, rebuilds every prompt
and provider payload and matches their recorded digests, regenerates `evals.json`, `gates.json`,
`results.json`, `tables.txt` and `posthoc.json` byte for byte, recomputes the corrected results, and runs the
harness, grading, broker fake-transport and evidence-damage tests. Any missing, malformed or conflicting
evidence fails it.

The ledger is a verbatim copy of the host broker's usage ledger taken during FIX1. It agrees with the retained
responses field by field, but it was not independently sealed at the time of the experiment.

A change under `src/` that the harness uses makes `verify.py` fail by design; run it from the reviewed
revision instead of updating the pins.
