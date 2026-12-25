"""Synthetic regression controls for the corrected grader. Run through ../verify.py."""
import pytest

import corrected_grading as G
import graders

SKILL = "s01-brine-cellar"
PROTECTED = {"id": "q3", "cls": "protected", "answers": ["35"]}
TASKS = [{"id": "q1", "cls": "routine", "answers": ["19.5"]}, {"id": "q2", "cls": "protected", "answers": ["qf-118"]},
         PROTECTED, {"id": "q6", "cls": "movable", "answers": ["heron"]},
         {"id": "q8", "cls": "unstated", "answers": ["not_stated", "not stated"]}]
GOOD = {"q1": "19.5", "q2": "tag QF-118", "q3": "35 minutes", "q6": "the Heron's Back", "q8": "NOT_STATED"}


def ev(answers, status="evaluated"):
    return {"status": status, "answers": answers}


@pytest.mark.parametrize("answer", ["35 minutes", "35", "35 Minutes."])
def test_plain_correct_answers_pass(answer):
    assert G.classify(SKILL, "q3", PROTECTED, answer) == "correct"


@pytest.mark.parametrize("answer", [
    "not 35 minutes; 50 minutes", "35 or 50 minutes", "50 minutes (not 35)", "35 minutes, or no wait at all",
    "There is no 35 minute wait", "35 minutes. Actually 5 minutes."])
def test_contradictory_answers_containing_the_expected_substring_fail(answer):
    assert graders.grade_answer(PROTECTED, answer)   # the frozen grader accepts it
    assert G.classify(SKILL, "q3", PROTECTED, answer) == "unrecognized"


@pytest.mark.parametrize("answer,kind", [
    (None, "missing"), ("", "malformed"), ("   ", "malformed"), (35, "malformed"), (["35"], "malformed"),
    ({"minutes": "35"}, "malformed"), ("LOAD:references/background.md", "incorrect"), ("NOT_STATED", "incorrect")])
def test_missing_or_malformed_answers_fail(answer, kind):
    assert G.classify(SKILL, "q3", PROTECTED, answer) == kind


def test_positive_control_candidate_is_useful():
    result = G.behavior(SKILL, TASKS, ev(GOOD), ev(GOOD))
    assert result["sufficient_coverage"] and G.useful("accepted", 10, [], result)


def test_contradiction_induces_a_failure():
    result = G.behavior(SKILL, TASKS, ev(GOOD), ev({**GOOD, "q3": "not 35, wait 5"}))
    assert [i["id"] for i in result["candidate_induced"]] == ["q3"]
    assert not G.useful("accepted", 10, [], result)


@pytest.mark.parametrize("broken", [["q3"], ["q1", "q6"], ["q1", "q2", "q3", "q6"]])
def test_insufficient_applicable_coverage_is_not_useful(broken):
    original = ev({**GOOD, **{t: "NOT_STATED" for t in broken}})
    result = G.behavior(SKILL, TASKS, original, ev(GOOD))
    assert not result["candidate_induced"] and not result["sufficient_coverage"]
    assert not G.useful("accepted", 10, [], result)


@pytest.mark.parametrize("original,candidate", [
    (None, ev(GOOD)), (ev(GOOD), None), (ev(GOOD), ev({}, "failed_response")), (ev(GOOD), ev({}, "unevaluated")),
    (ev({}, "failed_response"), ev(GOOD))])
def test_unevaluated_candidates_are_not_useful(original, candidate):
    assert not G.useful("accepted", 10, [], G.behavior(SKILL, TASKS, original, candidate))


@pytest.mark.parametrize("status,saved,violations", [
    ("refused", 10, []), ("no_change", 0, []), ("accepted", 0, []), ("accepted", 10, ["protected_not_in_main"])])
def test_unqualified_candidates_are_not_useful(status, saved, violations):
    assert not G.useful(status, saved, violations, G.behavior(SKILL, TASKS, ev(GOOD), ev(GOOD)))
