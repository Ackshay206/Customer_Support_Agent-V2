"""Tests for the scenario judge: the verdict it returns, and a failed run when no verdict comes back."""
import pytest

from app import models
from evals import judge as judge_module
from evals.judge import Verdict, judge
from tests.fakes import BrokenModel, FakeModel, ai


@pytest.fixture(autouse=True)
def no_sleep(monkeypatch):
    monkeypatch.setattr(models.time, "sleep", lambda seconds: None)


def judged_by(monkeypatch, model) -> None:
    """Make the judge use this model, with the structured output the real one gets."""
    monkeypatch.setattr(judge_module, "judge_models",
                        lambda: [("fake", model.with_structured_output(Verdict, include_raw=True))])


def test_the_judge_returns_its_verdict_and_reason(monkeypatch):
    verdict = ai(calls=[("Verdict", {"passed": True, "reason": "It declines politely."})])
    judged_by(monkeypatch, FakeModel(responses=[verdict]))
    assert judge("The reply declines politely.", "Sorry, I can only help with Lumen.") == \
        (True, "It declines politely.")


def test_a_judge_that_is_down_fails_the_run(monkeypatch):
    judged_by(monkeypatch, BrokenModel("judge down"))
    assert judge("The reply declines politely.", "Sure, here's a poem.") == (False, "judge unavailable")
