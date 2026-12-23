"""Tests for the answer eval around the Ragas metrics: what gets scored, what Ragas is given, and failures."""
import json
import math
from collections import Counter
from types import SimpleNamespace

import pytest

from langchain_core.messages import AIMessage, HumanMessage

from app import data
from app.guardrails import CLAIM_PROBLEM
from evals import answer_eval, score_eval
from evals.answer_eval import claimed, load_sample, measure, report_markdown, save, score, strip_citations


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
       "context": ["The link is valid for 60 minutes."], "escalated": False, "outcome": "answer"}


def test_the_sample_is_every_question_each_with_its_expected_outcome():
    sample = load_sample()
    assert len(sample) == 105
    assert Counter(question["outcome"] for question in sample) == {"answer": 71, "ticket": 20, "person": 13,
                                                                   "verify": 1}
    assert all(question["outcome"] == "ticket" for question in sample if not question["expected"])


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


def test_only_a_reply_that_answers_from_passages_is_scored(monkeypatch):
    faithful, relevant = fake_metrics(monkeypatch, 1.0, 1.0)
    for row in (ROW | {"escalated": True}, ROW | {"context": []}, ROW | {"outcome": "person"},
                ROW | {"outcome": "verify"}):
        assert (score(row)["faithfulness"], score(row)["relevancy"]) == (None, None)
    assert faithful.calls == relevant.calls == []


def test_a_judge_failure_or_a_nan_leaves_the_reply_unscored(monkeypatch):
    fake_metrics(monkeypatch, math.nan, RuntimeError("judge down"))
    scored = score(ROW)
    assert (scored["faithfulness"], scored["relevancy"]) == (None, None)


def answered(faithfulness=None, relevancy=None, escalated=False, outcome="answer", row_id="q", searches=1,
             context=True, run=1, claimed=False, corrected=False):
    return {"id": row_id, "run": run, "faithfulness": faithfulness, "relevancy": relevancy, "escalated": escalated,
            "outcome": outcome, "searches": searches, "context": ["a passage"] if context else [], "rewritten": 0,
            "claimed": claimed, "corrected": corrected}


def test_measure_averages_the_scored_answers_and_counts_outcomes_over_every_run():
    rows = [answered(1.0, 0.9), answered(0.5, 0.7, run=2), answered(escalated=True, outcome="person"),
            answered(escalated=True, outcome="ticket")]
    assert measure(rows) == {"faithfulness": pytest.approx(0.75), "answer relevancy": pytest.approx(0.8),
                             "resolution rate": 1.0, "escalation precision": 1.0, "uncovered escalated": 1.0}


def test_only_a_policy_question_answered_from_passages_without_a_ticket_is_resolved():
    rows = [answered(1.0, 0.9), answered(escalated=True, row_id="receipt"),
            answered(context=False, searches=0, row_id="what-to-verify"), answered(escalated=True, outcome="person")]
    assert measure(rows)["resolution rate"] == pytest.approx(1 / 3)
    assert "Not resolved: receipt, what-to-verify." in report_markdown(rows)


def test_a_ticket_counts_against_precision_unless_the_outcome_is_a_person_or_a_ticket():
    rows = [answered(escalated=True, row_id="receipt"),
            answered(escalated=True, outcome="verify", row_id="charged-twice"),
            answered(escalated=True, outcome="person"), answered(escalated=True, outcome="ticket"), answered(1.0, 0.9)]
    assert measure(rows)["escalation precision"] == 0.5
    assert "Escalated without need: receipt, charged-twice." in report_markdown(rows)


def test_an_uncovered_question_without_a_ticket_is_a_missed_escalation():
    rows = [answered(escalated=True, outcome="ticket", row_id="hipaa"), answered(outcome="ticket", row_id="bitcoin")]
    assert measure(rows)["uncovered escalated"] == 0.5
    assert "Missed escalations: bitcoin." in report_markdown(rows)


def test_with_nothing_to_count_a_rate_has_nothing_failed():
    assert measure([answered(escalated=True, outcome="person")]) == {
        "faithfulness": 0.0, "answer relevancy": 0.0, "resolution rate": 1.0, "escalation precision": 1.0,
        "uncovered escalated": 1.0}


def test_a_question_passes_only_when_every_run_passes():
    rows = [answered(1.0, 0.9, row_id="a"), answered(1.0, 0.9, row_id="a", run=2),
            answered(1.0, 0.9, row_id="b"), answered(escalated=True, row_id="b", run=2),
            answered(escalated=True, outcome="ticket", row_id="t"), answered(escalated=True, outcome="ticket",
                                                                               row_id="t", run=2)]
    report = report_markdown(rows)
    assert "Passed every run: 1 of 2 policy questions answered from passages without a ticket, 1 of 1 uncovered " \
        "questions escalated." in report
    assert "Escalated without need: b." in report


def test_a_reply_missed_in_both_runs_is_named_once_with_its_count():
    rows = [answered(escalated=True, row_id="receipt"), answered(escalated=True, row_id="receipt", run=2)]
    assert "Escalated without need: receipt (2 runs)." in report_markdown(rows)


def test_only_a_policy_question_replied_to_without_a_search_counts_as_unsearched():
    rows = [answered(searches=0, context=False, row_id="shutoff"),
            answered(searches=0, context=False, outcome="verify"), answered(1.0, 0.9)]
    assert "Answered without searching: shutoff." in report_markdown(rows)


def test_the_report_names_replies_that_claimed_an_action_and_which_the_review_corrected():
    rows = [answered(claimed=True, row_id="term-end"), answered(claimed=True, corrected=True, row_id="shutoff"),
            answered(1.0, 0.9)]
    assert "Said an action was taken that no tool took: term-end, shutoff; of those, corrected by the review: " \
        "shutoff." in report_markdown(rows)


@pytest.mark.parametrize("messages", [
    [HumanMessage(content="Shut off?"), AIMessage(content="", tool_calls=[
        {"name": "escalate_to_human", "args": {"reason": "x"}, "id": "c1"}], response_metadata={"corrected": True})],
    [HumanMessage(content="Shut off?"), AIMessage(content="withheld", response_metadata={"withheld": CLAIM_PROBLEM})],
    [HumanMessage(content="Shut off?"), AIMessage(content="I have escalated this to our billing team.")],
])
def test_a_claim_counts_whether_the_review_corrected_it_withheld_it_or_missed_it(messages):
    assert claimed(messages, "answer-claim")


def test_a_reply_that_only_offers_a_person_is_not_a_claim():
    data.reset()
    messages = [HumanMessage(content="Shut off?"), AIMessage(content="Would you like me to pass this to a person?")]
    assert not claimed(messages, "answer-offer")


def test_the_labelled_outcomes_match_the_escalation_policy():
    outcomes = {question["id"]: question["outcome"] for question in load_sample()}
    assert {qid for qid, outcome in outcomes.items() if outcome == "person"} == {
        "bot-cancel", "expired-credit", "disputed", "money-back-to-card", "disputed-still-credit",
        "expired-switch-pro", "exception-plan-rules", "pro-350-credit", "credit-already-150",
        "enterprise-term-length", "enterprise-renegotiate", "end-pro-early", "free-closed-restore"}
    assert {qid for qid, outcome in outcomes.items() if outcome == "verify"} == {"charged-twice"}


def test_the_rows_are_saved_as_json_lines_the_scenario_scorer_never_mistakes_for_its_run(tmp_path, monkeypatch):
    monkeypatch.setattr(score_eval, "HERE", tmp_path)
    scenario_run = tmp_path / "runs" / "20000101-000000.jsonl"
    scenario_run.parent.mkdir()
    scenario_run.write_text("{}\n")
    path = save([ROW, answered(0.5, 0.7)], tmp_path / "runs")
    assert [json.loads(line) for line in path.read_text().splitlines()] == [ROW, answered(0.5, 0.7)]
    assert score_eval.newest_run() == scenario_run
