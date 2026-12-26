#!/usr/bin/env bash
# Run this script inside a fresh, network-disabled namespace from repo root.
set -euo pipefail
base=ef6c897d0d75bf18ef4f020adf62207c27033222
python3 -IB -c 'from pathlib import Path; assert {l.split(":")[0].strip() for l in Path("/proc/net/dev").read_text().splitlines()[2:]} == {"lo"}'
# Stage C's historical census intentionally rejects later research files. Replay
# its exact accepted tree, not a weakened or filtered historical verifier.
git diff --exit-code "$base" -- src research/hsm-032 research/hsm-034 research/hsm-036 ':!research/hsm-036/stage_c2'
base_copy=$(mktemp -d)
trap 'rm -r -- "$base_copy"' EXIT
git archive "$base" src research | tar -xf - -C "$base_copy"
(cd "$base_copy" && python3 -B research/hsm-036/stage_c/verify.py)
python3 -B research/hsm-036/stage_c2/c2.py
python3 -B research/hsm-036/stage_c2/test_closeout.py
