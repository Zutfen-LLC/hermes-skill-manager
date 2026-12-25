# HSM-034 research (not product code)

Hybrid deterministic + targeted-inference compaction qualification,
synthetic only. Follow-up to #32 / PR #33 (`1155e38`).

- Read `experiment/RESULTS.md` for the Phase 0–D record and
  `experiment/PREREGISTRATION.md` for the frozen design and the
  authorization request. Status: **Phase E BLOCKED after E0-FIX1** —
  one accidental synthetic-fixture dispatch occurred during D1
  qualification (`experiment/INCIDENT_E0_D1.md`, $0.000007448, no
  private exposure); the additive correction layer separates
  offline verification from dispatch authority. Recovery campaign
  `hsm-034-e0-rec01` was then authorized and executed once
  (Phases E–F): verdict **INCONCLUSIVE/BLOCKED**, incremental
  qualified H−D = 0 — see `experiment/RESULTS_REC01.md`
  (evidence at `ff33e62`).
- `experiment/` holds the frozen panel, oracles, Arm A/D pipeline,
  strict graders, gated Arm H harness and offline results.
- `isolation/` holds the #34 broker instance (corrected #32 broker with
  #34 ceilings) and the live sandbox requalification procedure for host
  `hermes`. The #32 broker and evidence under `research/hsm-032/` are
  preserved untouched.

Offline checks (no broker, network or credentials; run suites in
separate processes):

    .venv/bin/python research/hsm-034/experiment/report.py   # regenerates results/
    uv run --with pytest python -m pytest research/hsm-034/experiment/test_harness.py -q
    cd research/hsm-034/isolation && python3 -m unittest test_broker034

`GO_MONITORING_ONLY` is preserved. This experiment does not authorize
production implementation, parser/validator changes, or processing of
real skills.
