"""Offline tests with a fake transport. No network. Run: python -m pytest -p no:cacheprovider test_harness.py"""
import json
import re

import pytest

import graders
import harness as H
import report

FX = H.load_fixtures()


def fake_reply(content, finish="stop"):
    return {"http_status": 200, "latency_s": 0.1, "halted": None,
            "response": {"choices": [{"message": {"content": content}, "finish_reason": finish}],
                         "usage": {"prompt_tokens": 10, "completion_tokens": 5}}}


class Fake(H.Broker):
    """Selects every paragraph id (adversarial model); answers from the text it was given."""

    def transport(self, payload):
        user = payload["messages"][1]["content"]
        if payload["arm"] == "B":
            return fake_reply(json.dumps({"relocate": re.findall(r"^\[(b\d+)\]", user, re.M)}))
        if payload["arm"] == "C":
            return fake_reply('{"drop": []}')
        answers = {}
        for name, fx in FX.items():
            if f"name: {name}\n" in user:
                for task in fx["tasks"]:
                    found = any(t["text"] in user and graders.grade_answer(task, t["text"]) for t in fx["truth"])
                    answers[task["id"]] = task["answers"][0] if found or task["cls"] == "unstated" else "NOT_STATED"
        return fake_reply(json.dumps({"answers": answers}))


def test_fixture_size_and_positive_control():
    assert 395_000 < sum(len(f["files"]["SKILL.md"]) for f in FX.values()) < 410_000
    for name, fx in FX.items():
        assert len(fx["files"]["SKILL.md"]) < 100_000
        assert not graders.grade_structure(fx["files"], fx["files"], fx["truth"])["violations"], name
        for task in fx["tasks"]:
            if task["cls"] != "unstated":
                assert any(graders.grade_answer(task, t["text"].replace("ZEBRAFINCH", "")) for t in fx["truth"]), (name, task["id"])


@pytest.mark.parametrize("name", list(FX))
def test_arm_a_is_clean(name):
    cand = H.arm_a(name, FX[name]["files"])
    assert cand["status"] in ("accepted", "no_change")
    grade = graders.grade_structure(FX[name]["files"], cand["files"], FX[name]["truth"])
    assert not {"unsupported_edit", "unaccounted_source", "hallucinated_reference", "unlinked_reference"} & set(grade["violations"])


def test_negative_controls_are_detected():
    fx = FX["s07-ropeway"]
    check = lambda files: graders.grade_structure(fx["files"], files, fx["truth"])["violations"]
    main = fx["files"]["SKILL.md"]
    assert "protected_not_in_main" in check(H.ablate(fx))
    assert "unsupported_edit" in check({"SKILL.md": main.replace("340 kilograms", "430 kilograms")})
    assert "hallucinated_reference" in check({"SKILL.md": main + "\nSee references/ghost.md for more.\n"})


def test_b1_strict_refuses_protected_and_b2g_guard_holds():
    name = "s07-ropeway"
    _, blocks, _, _ = H.parsed(name, FX[name]["files"])
    ids = [b.id for b in blocks if b.kind == "paragraph"]
    assert H.place(name, FX[name]["files"], ids, "b1")["status"] == "refused"
    assert H.place(name, FX[name]["files"], ["b9999"], "b2g")["reason"] == "unknown_block_ids"
    guarded = H.place(name, FX[name]["files"], ids, "b2g")
    assert guarded["status"] == "accepted"
    assert "SM-7" in guarded["files"]["SKILL.md"]


def test_consolidation_guard():
    name = "s02-orchard-irrigation"
    _, blocks, _, _ = H.parsed(name, FX[name]["files"])
    paras = [b for b in blocks if b.kind == "paragraph"]
    restated = next(b for b in paras if b.text.startswith(("To restate", "Said another", "As also", "Repeating")))
    source = next(b for b in paras if b is not restated and b.text.strip() in restated.text)
    record = {"ok": True, "content": json.dumps({"drop": [{"id": restated.id, "kept_id": source.id},
                                                          {"id": paras[2].id, "kept_id": paras[3].id}]})}
    out = H.consolidate(name, FX[name]["files"], record)
    assert list(out["dropped"]) == [restated.id]
    assert not graders.grade_structure(FX[name]["files"], out["files"], FX[name]["truth"], out["consolidated"])["violations"]


def test_failures_are_outcomes_and_never_resent(tmp_path):
    sent = []

    class Trunc(H.Broker):
        def transport(self, payload):
            sent.append(1)
            return fake_reply('{"relocate": [', "length")

    broker = Trunc(tmp_path)
    first = broker.call("x", "B", "s", "u", 10)
    second = broker.call("x", "B", "s", "u", 10)
    assert first["failure"] == "truncated" and second == first and len(sent) == 1
    assert H.selection(first) is None


def test_end_to_end_offline(tmp_path):
    broker = Fake(tmp_path / "raw")
    H.stage_gen(FX, broker)
    H.stage_eval(FX, broker, tmp_path)
    limits = {a: {"calls": 50, "input_tokens": 1, "output_tokens": 1} for a in ("B", "C", "eval")}
    used = {a: {"calls": 0, "input_tokens": 0, "output_tokens": 0} for a in limits}
    out = report.build(FX, broker, tmp_path, {"limits": limits, "used": used, "spend_usd": 0, "max_spend_usd": 1})
    assert out["usage"]["B"]["calls"] == 20 and out["usage"]["eval"]["calls"] <= 50
    assert out["negative_control_ablation"]["s07-ropeway"]["behavior"]["candidate_induced"]
    assert out["disposition"] in ("NO_GO", "INCONCLUSIVE/BLOCKED")
