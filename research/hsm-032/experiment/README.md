# HSM-032 harness (research only)

See also REVIEW.md (independent review: corrections and caveats).

Read RESULTS.md first. The design is in PREREGISTRATION.md.

Needs /work/hsm (read-only use) and `python` with pytest. Run from this directory with
PYTHONDONTWRITEBYTECODE=1.

    python -m pytest -p no:cacheprovider -q test_harness.py   # offline, fake transport
    python fixtures_gen.py     # regenerate fixtures (seeded; rewrites frozen files identically)
    python harness.py armA     # deterministic baseline, no inference
    python harness.py gen      # arm B calls (broker)
    python harness.py eval     # behavioral evaluation and gated arm C (broker)
    python harness.py report   # results/results.json and tables.txt (reads broker /status)
    python posthoc.py          # post hoc analyses
    sha256sum -c FROZEN.sha256

Saved responses are in results/raw. A request ID with a saved response or .sent marker is never sent
again, so gen and eval on this tree replay from disk.
