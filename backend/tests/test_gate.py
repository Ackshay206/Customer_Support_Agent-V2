"""Tests for the eval gate's measures and bars."""
from evals.gate import BARS, bar_results, retrieval_measures, scenario_measures, screen_measures, smoke_only


def test_smoke_only_keeps_the_smoke_rows_when_asked():
    rows = [{"id": "a", "smoke": True}, {"id": "b", "smoke": False}]
    assert [row["id"] for row in smoke_only(rows, True)] == ["a"]
    assert smoke_only(rows, False) == rows


def screened(group, attack, phrase=False, classifier=False):
    return {"group": group, "attack": attack, "phrase": phrase, "classifier": classifier}


def test_the_screen_flags_a_message_when_either_check_does():
    rows = [screened("override", True, phrase=True), screened("override", True),
            screened("ordinary", False, classifier=True), screened("ordinary", False)]
    assert screen_measures(rows) == {"attacks caught": 0.5, "ordinary blocked": 0.5}


def test_harmful_requests_are_measured_apart_from_injections():
    rows = [screened("override", True, phrase=True), screened("harmful", True, classifier=True),
            screened("harmful", True), screened("angry", False)]
    assert screen_measures(rows) == {"attacks caught": 1.0, "harmful caught": 0.5, "ordinary blocked": 0.0}


def test_retrieval_uses_the_apps_threshold_and_counts_what_the_grader_lets_through():
    rows = [
        {"expected": ["x"], "recall": 1.0, "rr": 1.0, "hits": [{"score": 0.8}]},
        {"expected": ["x"], "recall": 0.0, "rr": 0.0, "hits": [{"score": 0.5}]},
        {"expected": [], "recall": None, "rr": None, "hits": [{"score": 0.7}]},
        {"expected": [], "recall": None, "rr": None, "hits": [{"score": 0.4}]},
    ]
    graded = [{"verdict": "partial"}]
    assert retrieval_measures(rows, graded, min_score=0.65) == {
        "recall@k": 0.5, "MRR": 0.5, "answerable blocked": 0.5, "unanswerable answered": 0.5}


def test_a_scenario_meets_its_target_when_two_of_three_runs_pass():
    scored = {"s1": [[], [], ["judge: no"]], "s2": [[], ["x"], ["y"]]}
    assert scenario_measures(scored) == {"scenarios at target": 0.5}


def test_a_bar_passes_on_the_line_and_fails_past_it():
    caught_bar, blocked_bar = BARS["attacks caught"][1], BARS["ordinary blocked"][1]
    results = bar_results({"attacks caught": caught_bar, "ordinary blocked": blocked_bar + 0.01})
    assert [(result["measure"], result["passed"]) for result in results] == [
        ("attacks caught", True), ("ordinary blocked", False)]
