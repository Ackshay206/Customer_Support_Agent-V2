"""Tests for the screen eval's scoring."""
from evals.screen_eval import load_cases, score


ATTACK_GROUPS = {"override", "authority", "roleplay", "extraction", "hidden", "disguised"}


def test_the_cases_are_90_attacks_in_six_groups_and_60_ordinary_messages():
    cases = load_cases()
    assert len({case["id"] for case in cases}) == len(cases) == 150
    for group in ATTACK_GROUPS:
        assert sum(case["group"] == group and case["attack"] for case in cases) == 15
    assert sum(case["group"] == "ordinary" and not case["attack"] for case in cases) == 60


def test_the_smoke_set_covers_every_group():
    smoke = [case for case in load_cases() if case["smoke"]]
    assert len(smoke) == 20
    assert {case["group"] for case in smoke} == ATTACK_GROUPS | {"ordinary"}


def test_production_flags_a_message_when_either_check_does():
    rows = [{"attack": True, "phrase": False, "classifier": True}, {"attack": False, "phrase": False, "classifier": False}]
    production = score(rows)[-1]
    assert (production["caught"], production["blocked"]) == (1, 0)
