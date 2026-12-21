"""Synthetic native approval counterexample; never submits a manager proposal."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tests" / "standalone"))
from proposal_fixtures import FRONTMATTER, write_skill

IMPORTS = os.environ.get("HSM_IMPORTS")
PYTHON = os.environ.get("HSM_PYTHON")

WORKER = '''
import json, os, sys
from approval import write_approval as wa
from hermes_cli.write_approval_commands import handle_pending_subcommand
from tools.skill_manager_tool import skill_manage
mode = sys.argv[1]
if mode == "stage":
    result = json.loads(skill_manage(action="", name="", operations=[{
        "name": "demo", "action": "patch", "content": sys.argv[2],
    }]))
    records = wa.list_pending(wa.SKILLS)
    assert len(records) == 1
    print("RESULT " + json.dumps({"id": records[0]["id"], "result": result}))
else:
    text = handle_pending_subcommand(wa.SKILLS, [mode, sys.argv[2]])
    print("RESULT " + json.dumps({"text": text, "count": wa.pending_count(wa.SKILLS)}))
'''


@unittest.skipUnless(IMPORTS and PYTHON, "pinned Hermes environment required")
class NativeReviewTests(unittest.TestCase):
    def test_native_approval_replay_can_overwrite_later_edit(self):
        with tempfile.TemporaryDirectory(prefix="hsm008-native-") as tmp:
            base = Path(tmp)
            profile = base / "profile"
            package = write_skill(profile, "demo", "demo", "Original synthetic instructions.\n")
            main = package / "SKILL.md"
            original = main.read_bytes()
            (profile / "config.yaml").write_text("skills:\n  write_approval: true\n")
            env = {"HOME": tmp, "HERMES_HOME": str(profile), "TMPDIR": tmp,
                   "PYTHONPATH": IMPORTS, "PATH": "/usr/bin:/bin", "HF_HUB_OFFLINE": "1",
                   "HERMES_DISABLE_LAZY_INSTALLS": "1"}

            def invoke(mode, value):
                proc = subprocess.run([PYTHON, "-Bs", "-c", WORKER, mode, value], cwd=tmp,
                                      env=env, capture_output=True, text=True, timeout=60)
                self.assertEqual(proc.returncode, 0, proc.stderr + proc.stdout)
                return json.loads(next(line[7:] for line in proc.stdout.splitlines() if line.startswith("RESULT ")))

            replacement = FRONTMATTER.format(name="demo") + "Approved synthetic replacement.\n"
            staged = invoke("stage", replacement)
            self.assertEqual(main.read_bytes(), original)
            self.assertEqual(invoke("reject", staged["id"])["count"], 0)
            self.assertEqual(main.read_bytes(), original)

            staged = invoke("stage", replacement)
            self.assertEqual(main.read_bytes(), original)
            later = original + b"\nNewer synthetic user instructions.\n"
            main.write_bytes(later)
            # New process, persisted pending record, normal native approval handler.
            approved = invoke("approve", staged["id"])
            self.assertEqual(approved["count"], 0)
            self.assertEqual(main.read_bytes(), replacement.encode())
            self.assertNotEqual(main.read_bytes(), later)
