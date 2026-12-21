"""Verify the documented operator commands in a fresh, isolated installation.

Builds nothing: installs a prebuilt wheel offline into a new virtual environment, then runs the commands from
docs/release-guide.md against a disposable synthetic profile and checks the documented outcomes and exit codes.
Native skill files must be byte-identical before and after every step.

    python qualification/hsm009/verify_guide.py --wheel dist/hermes_skill_manager-0.1.0-py3-none-any.whl --out guide.json
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import venv
from pathlib import Path
from typing import Any, Optional

REPO = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(REPO), str(REPO / "tests" / "standalone")]

import proposal_fixtures as pf  # noqa: E402
from qualification.hsm009.common import dump_json, tree_hashes  # noqa: E402

GUIDE = REPO / "docs" / "release-guide.md"

# (label, argument template, expected exit codes). {P}=profile, {R}=review dir, {D}=review digest, {L}=location id.
COMMANDS: list[tuple[str, str, tuple[int, ...]]] = [
    ("version", "--version", (0,)),
    ("doctor", "doctor --root {P}", (0,)),
    ("doctor_json", "doctor --root {P} --json", (0,)),
    ("reconcile", "inventory reconcile --root {P} --retain-scans 90", (0,)),
    ("report", "inventory report --root {P} --json", (0,)),
    ("maintenance", "inventory maintenance --root {P}", (0,)),
    ("maintenance_json", "inventory maintenance --root {P} --json", (0,)),
    ("maintenance_thresholds",
     "inventory maintenance --root {P} --body-thresholds 12000 16000 24000 40000 "
     "--rapid-chars-per-day 1000 --rapid-percent-per-day 20 --json", (0,)),
    ("maintenance_location", "inventory maintenance --root {P} --location {L} --json", (0,)),
    ("proposal_dry_run", "proposal generate --root {P} --skill demo --json", (0,)),
    ("proposal_artifacts", "proposal generate --root {P} --skill demo --artifact-dir {R}/demo-1 --json", (0,)),
    ("proposal_validate", "proposal validate --root {P} --skill demo --artifact-dir {R}/demo-1 --json", (0,)),
    ("proposal_validate_digest",
     "proposal validate --root {P} --skill demo --artifact-dir {R}/demo-1 --reviewed-digest {D} --json", (0,)),
    ("proposal_apply_refused",
     "proposal apply --root {P} --skill demo --artifact-dir {R}/demo-1 --reviewed-digest {D} --json", (1,)),
    ("adapter_install", "adapter install --root {P}", (0,)),
    ("adapter_remove", "adapter remove --root {P}", (0,)),
]


def guide_mentions(argument_template: str, text: str) -> bool:
    """True when the guide documents this command (placeholders normalized to the guide's variable names)."""
    wanted = argument_template.replace("{P}", "$PROFILE").replace("{R}", "$REVIEW").replace("{D}", "$DIGEST") \
        .replace("{L}", "$LOCATION_ID")
    flattened = re.sub(r"\\\n", " ", text)
    return re.sub(r"\s+", " ", wanted) in re.sub(r"\s+", " ", flattened)


def run(cmd: list[str], env: dict[str, str], cwd: Path, timeout: int = 180) -> subprocess.CompletedProcess:
    return subprocess.run(cmd, env=env, cwd=str(cwd), capture_output=True, text=True, timeout=timeout)


def main(argv: Optional[list[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--wheel", required=True)
    parser.add_argument("--out", required=True)
    parser.add_argument("--python", default=sys.executable, help="interpreter used to create the fresh venv")
    parser.add_argument("--transient-unit", action="store_true",
                        help="also run the example service properties as a transient user unit against the synthetic profile")
    args = parser.parse_args(argv)
    guide_text = GUIDE.read_text(encoding="utf-8")
    report: dict[str, Any] = {"schema_version": 1, "steps": [], "wheel": Path(args.wheel).name}
    with tempfile.TemporaryDirectory(prefix="hsm009-guide-") as tmp:
        work = Path(tmp)
        home = work / "home"
        home.mkdir()
        venv_dir = work / "venv"
        venv.EnvBuilder(with_pip=True, clear=True).create(venv_dir)
        env = {"HOME": str(home), "PATH": f"{venv_dir / 'bin'}:/usr/bin:/bin", "LC_ALL": "C.UTF-8",
               "PIP_NO_INDEX": "1", "PIP_DISABLE_PIP_VERSION_CHECK": "1", "PYTHONNOUSERSITE": "1"}
        install = run([str(venv_dir / "bin" / "pip"), "install", "--no-deps", args.wheel], env, work)
        report["install"] = {"rc": install.returncode, "no_index": True}
        if install.returncode != 0:
            dump_json(Path(args.out), report)
            return 1
        exe = str(venv_dir / "bin" / "hermes-skill-manager")
        profile = work / "profile"
        (profile / "skills").mkdir(parents=True)
        profile.chmod(0o700)
        pf.write_skill(profile, "demo", "demo", pf.build_body_incident(30_000))
        pf.write_skill(profile, "tidy", "tidy", pf.build_body_legitimate_long(4_000))
        review = work / "review"
        review.mkdir(mode=0o700)
        before = tree_hashes(profile / "skills")
        state = {"D": "0" * 64, "L": "0" * 64}
        ok = True
        for label, template, expected in COMMANDS:
            arguments = template.format(P=profile, R=review, D=state["D"], L=state["L"]).split()
            done = run([exe, *arguments], env, home)
            record = {"step": label, "documented_in_guide": guide_mentions(template, guide_text),
                      "rc": done.returncode, "expected_rc": list(expected), "passed": done.returncode in expected}
            try:
                payload = json.loads(done.stdout)
            except ValueError:
                payload = None
            if label == "report" and payload:
                state["L"] = payload["skills"][0]["id"]
            if label == "proposal_validate" and payload:
                state["D"] = payload.get("review_digest", state["D"])
                record["status"] = payload.get("status")
            if label == "proposal_apply_refused" and payload:
                record.update(status=payload.get("status"), persisted=payload.get("persisted"),
                              native_approval_staged=payload.get("native_approval_staged"))
                record["passed"] = record["passed"] and payload.get("status") == "unsupported" \
                    and payload.get("persisted") is False and payload.get("native_approval_staged") is False
            if label == "proposal_dry_run" and payload:
                record["status"] = payload.get("status")
                record["passed"] = record["passed"] and not (review / "demo-1").exists()
            if label == "proposal_artifacts" and payload:
                record["status"] = payload.get("status")
                record["passed"] = record["passed"] and (review / "demo-1" / "proposal.json").is_file()
            record["native_skills_unchanged"] = tree_hashes(profile / "skills") == before
            record["passed"] = record["passed"] and record["native_skills_unchanged"] and record["documented_in_guide"]
            ok = ok and record["passed"]
            report["steps"].append(record)

        # schedule examples: syntax verification and (optionally) a transient run; the deployed scheduler is never touched
        service_text = (REPO / "docs/examples/hermes-skill-manager-reconcile.service").read_text().replace(
            "@HSM_BIN@", exe).replace("@PROFILE@", str(profile))
        timer_text = (REPO / "docs/examples/hermes-skill-manager-reconcile.timer").read_text()
        units = work / "units"
        units.mkdir()
        (units / "hermes-skill-manager-reconcile.service").write_text(service_text)
        (units / "hermes-skill-manager-reconcile.timer").write_text(timer_text)
        if shutil.which("systemd-analyze"):
            verify = subprocess.run(["systemd-analyze", "--user", "verify", str(units / "hermes-skill-manager-reconcile.service"),
                                     str(units / "hermes-skill-manager-reconcile.timer")], capture_output=True, text=True, timeout=60)
            report["unit_syntax"] = {"tool": "systemd-analyze --user verify", "rc": verify.returncode,
                                     "warnings": len([l for l in (verify.stdout + verify.stderr).splitlines() if l.strip()])}
            ok = ok and verify.returncode == 0
            calendar = subprocess.run(["systemd-analyze", "calendar", "*-*-* 03:15:00"], capture_output=True, text=True, timeout=30)
            report["calendar_expression"] = {"rc": calendar.returncode}
        else:
            report["unit_syntax"] = {"tool": None, "note": "systemd-analyze unavailable on this host"}
        if args.transient_unit and shutil.which("systemd-run"):
            unit = f"hsm009-verify-{os.getpid()}"
            props = [f"-p{line}" for line in service_text.splitlines()
                     if re.match(r"(UMask|Nice|IOSchedulingClass|NoNewPrivileges|PrivateNetwork|ProtectSystem|ProtectHome|"
                                 r"ReadWritePaths|LimitCORE|SuccessExitStatus|TimeoutStartSec)=", line)]
            exec_line = next(l for l in service_text.splitlines() if l.startswith("ExecStart=")).removeprefix("ExecStart=")
            transient = subprocess.run(["systemd-run", "--user", "--wait", "--collect", "--quiet", f"--unit={unit}",
                                        "-pType=oneshot", "-pStandardOutput=null", "-pStandardError=null", *props,
                                        *exec_line.split()], capture_output=True, text=True, timeout=120)
            report["transient_unit"] = {"rc": transient.returncode, "unit_is_transient_and_collected": True}
            ok = ok and transient.returncode == 0
        # disable / removal: the CLI stays removable and native skill files remain untouched
        removal = run([str(venv_dir / "bin" / "pip"), "uninstall", "-y", "hermes-skill-manager"], env, work)
        report["removal"] = {"pip_uninstall_rc": removal.returncode,
                             "console_script_gone": not (venv_dir / "bin" / "hermes-skill-manager").exists(),
                             "manager_state_retained": (profile / "skill-manager" / "state" / "inventory.sqlite3").is_file(),
                             "native_skills_unchanged": tree_hashes(profile / "skills") == before}
        ok = ok and removal.returncode == 0 and report["removal"]["console_script_gone"] and report["removal"]["native_skills_unchanged"]
        report["passed"] = ok
    dump_json(Path(args.out), report)
    print(f"guide verification: {'passed' if report['passed'] else 'FAILED'}")
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
