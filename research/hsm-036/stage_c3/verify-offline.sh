#!/usr/bin/env bash
# Run from the checkout root inside a network-disabled namespace.
set -euo pipefail
base=82acff65daa1f5a205f99a19e22b9603de3aec30
freeze=22ddbf0cc649cfeea9bfbf12a2d45a60fa833285
workload=8aa3df35e0b302c16ac2a3b542b6418caf647288b1cdfcef7e162cd09c1eae62
packet=research/hsm-036/stage_c3
python3 -IB -c 'from pathlib import Path; assert {l.split(":")[0].strip() for l in Path("/proc/net/dev").read_text().splitlines()[2:]} == {"lo"}'
git merge-base --is-ancestor "$freeze" HEAD
! git cat-file -e "$freeze:$packet/holdout.json"
git diff --exit-code "$freeze" -- "$packet/DEVELOPMENT.sha256"
git diff --exit-code "$base" -- src research/hsm-032 research/hsm-034 research/hsm-036 ":!$packet"
tmp=$(mktemp -d)
trap 'rm -rf -- "$tmp"' EXIT
mkdir "$tmp/predecessor"
git archive "$base" src research | tar -xf - -C "$tmp/predecessor"
# The C2 verifier needs access to accepted Git history and checks a strict diff.
# Reuse the repository objects, with the archived work tree pinned at C2 main.
(
  export GIT_DIR="$(git rev-parse --path-format=absolute --git-common-dir)"
  export GIT_WORK_TREE="$tmp/predecessor"
  export GIT_INDEX_FILE="$tmp/index"
  git read-tree "$base"
  cd "$GIT_WORK_TREE"
  bash research/hsm-036/stage_c2/verify-offline.sh
  python3 -B research/hsm-036/stage_c2/test_c2_live.py
)
(
  cd "$packet"
  if C3_RED=1 python3 -B test_c3.py > "$tmp/red.log" 2>&1; then
    printf '%s\n' 'permissive bypass unexpectedly passed' >&2; exit 1
  fi
  grep -F 'FAILED (failures=6)' "$tmp/red.log"
  python3 -B -m unittest -v test_c3 test_protocol
  printf '%s  %s\n' "$workload" results/WORKLOAD.json | sha256sum -c -
)
python3 -B "$packet/rehearse.py" "$tmp/first"
python3 -B "$packet/rehearse.py" "$tmp/second"
for name in WORKLOAD.json mock-report.json mock-tape.json; do
  cmp "$tmp/first/$name" "$tmp/second/$name"
  cmp "$tmp/first/$name" "$packet/results/$name"
done
PYTHONPATH="$packet" python3 -B -c 'import json; from pathlib import Path; import rehearse as r; p,k=r.panel(); folder=r.HERE/"results"; report,_=r.run(p,k,r.schedule(p),replay=json.loads((folder/"mock-tape.json").read_bytes())); assert r.canonical(report)==(folder/"mock-report.json").read_bytes()'
printf '%s\n' 'C3 retained mock replay, predecessor scope, and freeze verified; no live calls.'
