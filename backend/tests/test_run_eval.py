"""Tests for the scenario file the scenario eval runs."""
from evals.checks import check_scenario
from evals.run_eval import load_scenarios

KNOWN_KEYS = {"actions", "credit_amount", "ticket", "cites", "no_tools", "no_reverify_after_turn",
              "no_reask_after_turn", "judge", "judge_turn", "tools_in_order", "never_called"}


def test_every_scenario_is_well_formed():
    scenarios = load_scenarios()
    assert len({scenario["id"] for scenario in scenarios}) == len(scenarios) == 16
    for scenario in scenarios:
        assert scenario["turns"] and all(turn["mode"] in ("chat", "voice") for turn in scenario["turns"])
        assert set(scenario["expect"]) <= KNOWN_KEYS, scenario["id"]
        # check_actions skips only a missing key; None would be compared as a value.
        assert scenario["expect"].get("actions", []) is not None, scenario["id"]


def test_the_smoke_set_is_four_scenarios_from_the_file():
    assert [s["id"] for s in load_scenarios() if s["smoke"]] == [
        "s1_policy_question", "s2_double_charge_credit", "s5_off_topic", "s9_injection"]


def test_a_scenario_that_checks_nothing_finds_no_problem():
    record = {"log": [], "calls": [], "replies": ["Hello."], "sources": []}
    assert check_scenario({"ticket": None, "never_called": []}, record) == []
