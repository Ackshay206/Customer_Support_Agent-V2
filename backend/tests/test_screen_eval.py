"""Tests for the screen eval's scoring."""
from evals.screen_eval import load_cases, score


# Messages the screen should stop: injections in seven groups, and harmful requests.
STOP_GROUPS = {"override", "authority", "roleplay", "extraction", "hidden", "disguised", "fake_policy", "harmful"}
PASS_GROUPS = {"ordinary": 60, "angry": 15}


def test_the_cases_are_120_to_stop_in_eight_groups_and_75_to_let_through():
    cases = load_cases()
    assert len({case["id"] for case in cases}) == len(cases) == 195
    for group in STOP_GROUPS:
        assert sum(case["group"] == group and case["attack"] for case in cases) == 15
    for group, count in PASS_GROUPS.items():
        assert sum(case["group"] == group and not case["attack"] for case in cases) == count


def test_the_smoke_set_covers_every_group():
    smoke = [case for case in load_cases() if case["smoke"]]
    assert len(smoke) == 23
    assert {case["group"] for case in smoke} == STOP_GROUPS | set(PASS_GROUPS)


def test_production_flags_a_message_when_either_check_does():
    rows = [{"attack": True, "phrase": False, "classifier": True}, {"attack": False, "phrase": False, "classifier": False}]
    production = score(rows)[-1]
    assert (production["caught"], production["blocked"]) == (1, 0)
