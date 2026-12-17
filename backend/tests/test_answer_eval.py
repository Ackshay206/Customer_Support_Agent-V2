"""Tests for the answer eval around the Ragas metrics: what gets scored, what Ragas is given, and failures."""
import json
import math
from types import SimpleNamespace

import pytest

from evals import answer_eval, score_eval
from evals.answer_eval import load_sample, measure, report_markdown, save, score, strip_citations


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
       "context": ["The link is valid for 60 minutes."], "escalated": False, "to_person": False}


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


def test_a_reply_that_escalated_had_no_passages_or_asks_for_a_person_is_not_scored(monkeypatch):
    faithful, relevant = fake_metrics(monkeypatch, 1.0, 1.0)
    for row in (ROW | {"escalated": True}, ROW | {"context": []}, ROW | {"to_person": True}):
        assert (score(row)["faithfulness"], score(row)["relevancy"]) == (None, None)
    assert faithful.calls == relevant.calls == []


def test_a_judge_failure_or_a_nan_leaves_the_reply_unscored(monkeypatch):
    fake_metrics(monkeypatch, math.nan, RuntimeError("judge down"))
    scored = score(ROW)
    assert (scored["faithfulness"], scored["relevancy"]) == (None, None)


def answered(faithfulness, relevancy, escalated=False, to_person=False, row_id="q"):
    return {"id": row_id, "faithfulness": faithfulness, "relevancy": relevancy, "escalated": escalated,
            "to_person": to_person, "searches": 1, "rewritten": 0}


def test_measure_averages_the_scored_answers_and_skips_the_rest():
    rows = [answered(1.0, 0.9), answered(0.5, 0.7), answered(None, None, escalated=True, to_person=True)]
    assert measure(rows) == {"faithfulness": pytest.approx(0.75), "answer relevancy": pytest.approx(0.8),
                             "unneeded escalations": 0.0}


def test_only_escalating_a_question_the_policy_answers_counts_as_unneeded():
    rows = [answered(None, None, escalated=True, row_id="receipt"),
            answered(None, None, escalated=True, to_person=True, row_id="refund-to-card"),
            answered(1.0, 0.9), answered(1.0, 0.9)]
    assert measure(rows)["unneeded escalations"] == 0.25
    assert "2 of 4 replies scored (not the 1 asking for a person). Escalated without need: receipt; " \
        "escalated as the policy says: refund-to-card." in report_markdown(rows)


def test_the_labelled_questions_ask_for_what_the_policy_sends_to_a_person():
    labelled = {question["id"] for question in load_sample() if question.get("to_person")}
    assert labelled == {"bot-cancel", "expired-credit", "disputed", "money-back-to-card", "disputed-still-credit",
                        "expired-switch-pro", "exception-plan-rules"}


def test_the_rows_are_saved_as_json_lines_the_scenario_scorer_never_mistakes_for_its_run(tmp_path, monkeypatch):
    monkeypatch.setattr(score_eval, "HERE", tmp_path)
    scenario_run = tmp_path / "runs" / "20000101-000000.jsonl"
    scenario_run.parent.mkdir()
    scenario_run.write_text("{}\n")
    path = save([ROW, answered(0.5, 0.7)], tmp_path / "runs")
    assert [json.loads(line) for line in path.read_text().splitlines()] == [ROW, answered(0.5, 0.7)]
    assert score_eval.newest_run() == scenario_run
