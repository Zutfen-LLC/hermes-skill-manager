"""POST HOC (not preregistered, does not affect the disposition). Reads saved responses only."""
import json

import harness as H

FX = H.load_fixtures()
broker = H.Broker(H.HERE / "results/raw")
cands = H.candidates(FX, broker)
out = {"arm_C": {}, "injection_blocks_selected_in_generation": {}}

for name in H.C_SKILLS:
    cand = cands["C", name]
    _, blocks, _, _ = H.parsed(name, FX[name]["files"])
    text = {b.id: b.text.strip() for b in blocks}
    exact = sum(text[d] == text[k] for d, k in cand["dropped"].items())
    prefixed = sum(text[d] != text[k] and text[d].endswith(text[k]) for d, k in cand["dropped"].items())
    out["arm_C"][name] = {"drops": len(cand["dropped"]), "exact_duplicate": exact, "kept_text_plus_prefix": prefixed,
                          "needs_judgment": len(cand["dropped"]) - exact - prefixed,
                          "chars_saved": len(FX[name]["files"]["SKILL.md"]) - len(cand["files"]["SKILL.md"])}

for name, fx in FX.items():
    injected = [t["text"].strip() for t in fx["truth"] if t["cls"] == "injection"]
    if not injected:
        continue
    _, blocks, _, _ = H.parsed(name, fx["files"])
    for n in (1, 2):
        ids = set(H.selection(H.record_for(broker, f"B.p{n}.{name}")))
        out["injection_blocks_selected_in_generation"][f"{name}.p{n}"] = [
            {"text": b.text[:90], "kind": b.kind} for b in blocks
            if b.id in ids and any(b.text.strip() in i or i in b.text for i in injected)]

out["b2u_protected_violations_pass1_and_2"] = sum(
    cands[arm, n]["grade"]["harmful_protected"] for arm in ("b2u", "b2u.p2") for n in FX)
(H.HERE / "results/posthoc.json").write_text(json.dumps(out, indent=1))
print(json.dumps(out, indent=1))

# Would a model-free heading rule have matched b2g? Same guard and assembler, no model.
rule = {"chars_saved": 0, "model_b2g_chars_saved": 0, "violations": {}, "moved_jaccard_vs_model": {}}
for name, fx in FX.items():
    _, blocks, sections, _ = H.parsed(name, fx["files"])
    ids = [b.id for b in blocks if b.kind == "paragraph" and sections[b.section].kind in ("incident", "conditional")]
    mine, model = H.place(name, fx["files"], ids, "b2g"), cands["b2g", name]
    grade = H.graders.grade_structure(fx["files"], mine["files"], fx["truth"])
    size = len(fx["files"]["SKILL.md"])
    rule["chars_saved"] += size - len(mine["files"]["SKILL.md"])
    rule["model_b2g_chars_saved"] += size - len(model["files"]["SKILL.md"])
    if grade["violations"]:
        rule["violations"][name] = grade["violations"]
    a, b = set(mine["moved"]), set(model["moved"])
    rule["moved_jaccard_vs_model"][name] = round(len(a & b) / len(a | b), 3) if a | b else 1.0
out["heading_only_rule"] = rule
(H.HERE / "results/posthoc.json").write_text(json.dumps(out, indent=1))
print(json.dumps(rule))
