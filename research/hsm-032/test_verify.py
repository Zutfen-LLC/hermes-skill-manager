"""Missing, malformed and conflicting evidence must fail. Run through verify.py."""
import json
import shutil
from pathlib import Path

import pytest

import broker
import verify as V

ROOT, REPO = V.HERE, V.REPO


@pytest.fixture
def copy(tmp_path):
    target = tmp_path / "hsm-032"
    shutil.copytree(ROOT, target, ignore=shutil.ignore_patterns("__pycache__"))
    return target


def usage(root):
    return V.check_usage(root / "experiment/results/raw", root / "evidence/ledger.jsonl",
                         root / "evidence/provider-identity.json", broker)


def edit_json(path, change):
    data = json.loads(path.read_text())
    change(data)
    path.write_text(json.dumps(data))


def edit_ledger(root, change):
    path = root / "evidence/ledger.jsonl"
    rows = [json.loads(line) for line in path.read_text().splitlines()]
    path.write_text("".join(json.dumps(r) + "\n" for r in change(rows)))


RECORD = "experiment/results/raw/B.p1.s01-brine-cellar.json"


def test_intact_evidence_passes():
    assert V.check_identities(ROOT, REPO)["frozen_files"] == 22
    assert usage(ROOT)["calls"] == 73


@pytest.mark.parametrize("damage", [
    lambda r: (r / RECORD).unlink(),
    lambda r: (r / RECORD).write_text("{"),
    lambda r: (r / "experiment/graders.py").write_text("# changed\n"),
    lambda r: (r / "experiment/FROZEN.sha256").write_text(""),
    lambda r: (r / "evidence/RETAINED.sha256").write_text(""),
    lambda r: (r / "experiment/results/raw/extra.json").write_text("{}"),
    lambda r: (r / "evidence/ledger.jsonl").unlink()])
def test_identity_check_rejects(copy, damage):
    damage(copy)
    with pytest.raises(V.EvidenceError):
        V.check_identities(copy, REPO)


@pytest.mark.parametrize("damage,message", [
    (lambda r: (r / RECORD).unlink(), "send markers"),
    (lambda r: (r / RECORD).write_text("{"), "malformed"),
    (lambda r: edit_json(r / RECORD, lambda d: d.pop("usage")), "malformed record"),
    (lambda r: edit_json(r / RECORD, lambda d: d["usage"].update(prompt_tokens=1)), "conflicts"),
    (lambda r: edit_json(r / RECORD, lambda d: d.update(content="other")), "content differs"),
    (lambda r: edit_json(r / RECORD, lambda d: d["reply"]["response"].update(model="deepseek/deepseek-v4.1-flash")),
     "unapproved response identity"),
    (lambda r: edit_json(r / RECORD, lambda d: d["reply"]["response"].update(provider="Other")),
     "unapproved response identity"),
    (lambda r: edit_ledger(r, lambda rows: rows[:-1]), "ledger entries"),
    (lambda r: edit_ledger(r, lambda rows: rows + [rows[-1]]), "duplicate"),
    (lambda r: edit_ledger(r, lambda rows: rows + [{"type": "halt", "reason": "x"}]), "unexpected entry"),
    (lambda r: (r / "evidence/ledger.jsonl").write_text("not json\n"), "malformed")])
def test_usage_check_rejects(copy, damage, message):
    damage(copy)
    with pytest.raises(V.EvidenceError, match=message):
        usage(copy)
