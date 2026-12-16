"""Tests for the answer eval around the Ragas metrics: what gets scored, what Ragas is given, and failures."""
import math
from types import SimpleNamespace

import pytest

from evals import answer_eval
from evals.answer_eval import load_sample, measure, score, strip_citations


class FakeMetric:
    """A Ragas metric stand-in that records its inputs and returns a fixed value (or raises one)."""

    def __init__(self, value):
        self.value, self.calls = value, []

    def score(self, **kwargs):
        self.calls.append(kwargs)
        if isinstance(self.value, Exception):
            raise self.value
        return SimpleNamespace(value=self.value)


def fake_metrics(monkeypatch, faithful, relevant) -> tuple[FakeMetric, FakeMetric]:
    """Replace Ragas's faithfulness and answer relevancy with fakes."""
    metrics = FakeMetric(faithful), FakeMetric(relevant)
    monkeypatch.setattr(answer_eval, "metrics", lambda: metrics)
    return metrics


ROW = {"question": "How long is the reset link valid?", "reply": "60 minutes [account-and-login#1].",
       "context": ["The link is valid for 60 minutes."], "escalated": False}


def test_the_sample_is_every_answerable_question_any_plan_can_see():
    sample = load_sample()
    assert len(sample) == 58
    assert all(question["expected"] and question["tier"] == "all" for question in sample)


def test_citations_are_stripped_before_the_reply_is_judged():
    assert strip_citations("Credits apply next invoice [refunds-and-credits#1, billing#2].") == \
        "Credits apply next invoice."


def test_ragas_gets_the_question_the_reply_without_citations_and_the_passages(monkeypatch):
    faithful, relevant = fake_metrics(monkeypatch, 1.0, 0.9)
    scored = score(ROW)
    assert (scored["faithfulness"], scored["relevancy"]) == (1.0, 0.9)
    assert faithful.calls == [{"user_input": ROW["question"], "response": "60 minutes.",
                               "retrieved_contexts": ROW["context"]}]
    assert relevant.calls == [{"user_input": ROW["question"], "response": "60 minutes."}]


def test_an_escalated_reply_or_one_without_passages_is_not_scored(monkeypatch):
    faithful, relevant = fake_metrics(monkeypatch, 1.0, 1.0)
    for row in (ROW | {"escalated": True}, ROW | {"context": []}):
        assert (score(row)["faithfulness"], score(row)["relevancy"]) == (None, None)
    assert faithful.calls == relevant.calls == []


def test_a_judge_failure_or_a_nan_leaves_the_reply_unscored(monkeypatch):
    fake_metrics(monkeypatch, math.nan, RuntimeError("judge down"))
    scored = score(ROW)
    assert (scored["faithfulness"], scored["relevancy"]) == (None, None)


def test_measure_averages_the_scored_answers_and_skips_the_rest():
    rows = [{"faithfulness": 1.0, "relevancy": 0.9}, {"faithfulness": 0.5, "relevancy": 0.7},
            {"faithfulness": None, "relevancy": None}]
    assert measure(rows) == {"faithfulness": pytest.approx(0.75), "answer relevancy": pytest.approx(0.8)}
