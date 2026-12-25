#!/usr/bin/env python3
"""Offline verification of HSM-032. No broker, network or credentials.

    python research/hsm-032/verify.py             # verify evidence, reconstruct, run tests
    python research/hsm-032/verify.py --write     # regenerate corrected/corrected_results.json only

Needs pytest. Writes only to a temporary directory (except with --write).
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
from pathlib import Path

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]

# Trust anchors: the manifests are themselves pinned, so editing one is detected.
PINS = {
    "experiment/FROZEN.sha256": "c9781449cc895abae192f92104cb5dfa1c5a0d32ec85ab9774a496f5edf8842d",
    "evidence/RETAINED.sha256": "7d20fef976c9903d817f3a58c8325c6ec82e4c85662840a7d52adb785687bddc",
    "evidence/PRODUCT_SRC.sha256": "10d3df4c06fb0fd3c12df2d0cf031ec7b95d6f64eda6d84a5f0ccd53e5df1df5",
    "evidence/ledger.jsonl": "7c933602f0793696d5c46becc52d28397f778d7627cadea6d25cefcafced75d7",
    "evidence/provider-identity.json": "02f9a98634f89abfb8a495bd687e8d88a339d142a1513577708bb368549175ef",
}


class EvidenceError(Exception):
    pass


def require(condition, message):
    if not condition:
        raise EvidenceError(message)


def sha(data: bytes | str) -> str:
    return hashlib.sha256(data.encode() if isinstance(data, str) else data).hexdigest()


def read_json(path: Path):
    try:
        return json.loads(path.read_text())
    except (OSError, ValueError) as exc:
        raise EvidenceError(f"missing or malformed: {path.name} ({type(exc).__name__})") from None


def check_manifest(manifest: Path, base: Path) -> set[str]:
    listed = set()
    for line in manifest.read_text().splitlines():
        digest, rel = line.split("  ", 1)
        require((base / rel).is_file(), f"missing file: {rel}")
        require(sha((base / rel).read_bytes()) == digest, f"identity mismatch: {rel}")
        listed.add(rel)
    return listed


def check_identities(root: Path, repo: Path) -> dict:
    """Frozen methodology/fixtures, retained historical files and the product source used."""
    for rel, digest in PINS.items():
        require((root / rel).is_file(), f"missing file: {rel}")
        require(sha((root / rel).read_bytes()) == digest, f"identity mismatch: {rel}")
    frozen = check_manifest(root / "experiment/FROZEN.sha256", root / "experiment")
    retained = check_manifest(root / "evidence/RETAINED.sha256", root)
    present = {p.relative_to(root).as_posix() for p in (root / "experiment").rglob("*")
               if p.is_file() and not {"__pycache__", ".pytest_cache"} & set(p.parts)}
    extra = sorted(present - retained)
    require(not extra, f"unexpected evidence files: {extra[:5]}")
    source = check_manifest(root / "evidence/PRODUCT_SRC.sha256", repo)
    return {"frozen_files": len(frozen), "retained_files": len(retained), "product_source_files": len(source)}


def check_usage(raw: Path, ledger_path: Path, identity_path: Path, broker) -> dict:
    """Every retained response against its send marker, the broker ledger and the approved identities."""
    identity = read_json(identity_path)
    permaslug = identity["endpoint"]["name"].split(" | ", 1)[1]
    require(broker.APPROVED_RESPONSE_MODELS == {identity["endpoint"]["model_id"], permaslug},
            "broker model allowlist differs from the retained endpoint listing")
    reserve, settle = {}, {}
    for number, line in enumerate(ledger_path.read_text().splitlines(), 1):
        try:
            row = json.loads(line)
            target = {"reserve": reserve, "settle": settle}.get(row["type"])
            require(target is not None, f"ledger line {number}: unexpected entry {row['type']!r}")
            require(row["request_id"] not in target, f"ledger line {number}: duplicate {row['type']}")
            target[row["request_id"]] = row
        except (ValueError, KeyError) as exc:
            raise EvidenceError(f"ledger line {number} malformed ({type(exc).__name__})") from None
    records = {p.stem for p in raw.glob("*.json")}
    require(records == {p.stem for p in raw.glob("*.sent")}, "responses and send markers do not match")
    require(records == set(reserve) == set(settle), "responses and ledger entries do not match")
    totals = {"calls": 0, "input_tokens": 0, "output_tokens": 0, "cost_usd": 0.0}
    models = set()
    for rid in sorted(records):
        record, row = read_json(raw / f"{rid}.json"), settle[rid]
        try:
            response, usage = record["reply"]["response"], record["usage"]
            require(record["request_id"] == rid and record["arm"] == reserve[rid]["arm"], f"{rid}: id/arm conflict")
            require(broker.identity_approved(response), f"{rid}: unapproved response identity")
            pairs = [("model", response["model"]), ("provider", response["provider"]),
                     ("generation_id", response["id"]), ("http_status", record["reply"]["http_status"]),
                     ("finish_reason", record["finish_reason"]), ("input_tokens", usage["prompt_tokens"]),
                     ("output_tokens", usage["completion_tokens"]), ("cost_usd", usage["cost"])]
            for field, value in pairs:
                require(row[field] == value, f"{rid}: {field} conflicts with the ledger")
            require(row["usage_reported"] is True and usage == response["usage"], f"{rid}: usage conflict")
            choice = response["choices"][0]
            require(record["content"] == choice["message"]["content"]
                    and record["finish_reason"] == choice["finish_reason"], f"{rid}: content differs from response")
        except (KeyError, IndexError, TypeError) as exc:
            raise EvidenceError(f"{rid}: malformed record ({type(exc).__name__})") from None
        models.add(response["model"])
        totals["calls"] += 1
        for field in ("input_tokens", "output_tokens", "cost_usd"):
            totals[field] += row[field]
    totals["cost_usd"] = round(totals["cost_usd"], 10)
    return {**totals, "response_models": sorted(models)}


def block_network():
    def refuse(*args, **kwargs):
        raise EvidenceError("network access attempted during offline verification")
    socket.socket.connect = refuse
    socket.socket.connect_ex = refuse


def load_modules(root: Path, repo: Path):
    # Import the product first so the frozen harness's /work/hsm path entry cannot substitute another copy.
    sys.path[:0] = [str(repo / "src"), str(root / "experiment"), str(root / "corrected"), str(root / "isolation")]
    import hermes_skill_manager.proposal_transform
    import hermes_skill_manager.proposals
    require(Path(hermes_skill_manager.__file__).resolve().is_relative_to((repo / "src").resolve()),
            "product imported from an unexpected location")
    import broker
    import corrected_grading
    import harness
    import report
    return harness, report, broker, corrected_grading


def reconstruct(root: Path, work: Path, H, report, broker) -> tuple[dict, tuple]:
    """Replay the frozen harness stages over retained responses; compare with the retained outputs."""
    original = root / "experiment/results"
    shutil.copytree(original / "raw", work / "raw")
    ledger = broker.Ledger(str(root / "evidence/ledger.jsonl"))
    used_ids = set()

    class Replay(H.Broker):
        def transport(self, payload):
            raise EvidenceError("replay attempted to send a request")

        def call(self, request_id, arm, system, user, max_tokens):
            path, marker = self.raw / f"{request_id}.json", self.raw / f"{request_id}.sent"
            require(path.is_file() and marker.is_file(), f"missing retained response: {request_id}")
            payload = {"request_id": request_id, "arm": arm, "model": H.MODEL, "max_tokens": max_tokens,
                       "temperature": 0, "seed": H.SEED, "response_format": {"type": "json_object"},
                       "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}]}
            require(marker.read_text() == sha(json.dumps(payload)), f"{request_id}: rebuilt prompt differs")
            sent, bound, _ = broker.validate(broker.Ledger(str(work / "unused.jsonl")), payload)
            entry = ledger.calls[request_id]
            require(entry["payload_sha256"] == sha(json.dumps(sent, sort_keys=True)),
                    f"{request_id}: provider payload differs from the ledger")
            require(bound <= broker.ARMS[arm][1], f"{request_id}: input bound over ceiling")
            used_ids.add(request_id)
            return read_json(path)

    replay = Replay(work / "raw")
    fixtures = H.load_fixtures()
    H.stage_gen(fixtures, replay)
    H.stage_eval(fixtures, replay, work)
    require(used_ids == set(ledger.calls), "retained responses not all reproduced by the harness")
    arms, cost = ledger.totals()
    status = {"used": arms, "spend_usd": cost, "max_spend_usd": broker.MAX_SPEND, "halted": ledger.halted,
              "limits": {a: dict(zip(("calls", "input_tokens", "output_tokens"), v)) for a, v in broker.ARMS.items()}}
    results = report.build(fixtures, replay, work, status)
    for name in ("evals.json", "gates.json", "results.json", "tables.txt"):
        require((work / name).read_bytes() == (original / name).read_bytes(), f"reconstructed {name} differs")
    require((root / "experiment/results.json").read_bytes() == (work / "results.json").read_bytes(),
            "experiment/results.json differs")
    done = read_json(work / "evals.json")
    return results, (fixtures, H.candidates(fixtures, replay), done)


BOOT = ("import sys,socket,runpy\n"
        "def no(*a,**k): raise RuntimeError('network access attempted')\n"
        "socket.socket.connect=socket.socket.connect_ex=no\n"
        "sys.path[:0]=sys.argv[1].split(':')\n"
        "import hermes_skill_manager.proposal_transform, hermes_skill_manager.proposals\n")


def run_child(root: Path, repo: Path, work: Path, code: str, args=(), cwd=None) -> str:
    paths = ":".join(str(p) for p in (repo / "src", root / "experiment", root / "corrected", root / "isolation", root))
    env = {"PATH": os.environ.get("PATH", "/usr/bin"), "HOME": str(work), "TMPDIR": str(work),
           "PYTHONDONTWRITEBYTECODE": "1", "PYTEST_DISABLE_PLUGIN_AUTOLOAD": "1"}
    done = subprocess.run([sys.executable, "-c", BOOT + code, paths, *args], cwd=cwd or work, env=env,
                          capture_output=True, text=True, timeout=600)
    require(done.returncode == 0, "child check failed:\n" + (done.stdout + done.stderr)[-4000:])
    return done.stdout


def check_posthoc(root: Path, repo: Path, work: Path):
    """The historical post hoc script writes beside itself, so run it on a copy."""
    copy = work / "experiment"
    shutil.copytree(root / "experiment", copy, ignore=shutil.ignore_patterns("__pycache__"))
    run_child(root, repo, work, "sys.path.insert(0, sys.argv[2]); runpy.run_path(sys.argv[2] + '/posthoc.py')",
              [str(copy)])
    require((copy / "results/posthoc.json").read_bytes() == (root / "experiment/results/posthoc.json").read_bytes(),
            "reconstructed posthoc.json differs")


def run_tests(root: Path, repo: Path, work: Path) -> list[str]:
    summaries = []
    for rel in ("experiment/test_harness.py", "corrected/test_corrected_grading.py",
                "isolation/test_broker.py", "test_verify.py"):
        out = run_child(root, repo, work, "import pytest; sys.exit(pytest.main("
                        "['-q', '-p', 'no:cacheprovider', '--rootdir', sys.argv[3], sys.argv[2]]))",
                        [str(root / rel), str(root)])
        summary = out.strip().splitlines()[-1]
        require("passed" in summary and "skipped" not in summary, f"{rel}: {summary}")
        summaries.append(f"{rel}: {summary}")
    return summaries


def verify(root: Path = HERE, repo: Path = REPO, write: bool = False, tests: bool = True) -> dict:
    out = {}
    out["identities"] = check_identities(root, repo)
    block_network()
    H, report, broker, grading = load_modules(root, repo)
    out["usage"] = check_usage(root / "experiment/results/raw", root / "evidence/ledger.jsonl",
                               root / "evidence/provider-identity.json", broker)
    with tempfile.TemporaryDirectory() as tmp:
        work = Path(tmp).resolve()
        stdout, sys.stdout = sys.stdout, open(os.devnull, "w")
        try:
            results, (fixtures, cands, done) = reconstruct(root, work, H, report, broker)
            corrected = grading.evaluate(H, fixtures, cands, done, results)
        finally:
            sys.stdout.close()
            sys.stdout = stdout
        out["original_disposition"] = results["disposition"]
        rendered = json.dumps(corrected, indent=1) + "\n"
        target = root / "corrected/corrected_results.json"
        if write:
            target.write_text(rendered)
        require(target.is_file() and target.read_text() == rendered, "corrected results differ or are missing")
        out["corrected"] = {k: corrected[k] for k in ("answer_classes", "changed_answer_classifications",
                                                      "changed_candidate_classifications", "arms")}
        check_posthoc(root, repo, work)
        if tests:
            out["tests"] = run_tests(root, repo, work)
    return out


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--write", action="store_true")
    args = parser.parse_args()
    try:
        out = verify(write=args.write, tests=not args.write)
    except EvidenceError as exc:
        print(f"VERIFICATION FAILED: {exc}")
        return 1
    print(json.dumps(out, indent=1))
    print("CORRECTED RESULTS WRITTEN" if args.write else "VERIFICATION PASSED")
    return 0


if __name__ == "__main__":
    sys.exit(main())
