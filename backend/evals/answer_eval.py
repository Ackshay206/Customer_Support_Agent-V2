"""Answer eval: what the real agent does with every question in questions.jsonl, and how good its answers are.

    questions.jsonl (105, each with an expected outcome) ─► one chat turn each, ANSWER_RUNS times (live)
        ─► the reply, the passages search_policy gave the agent, and the tools it called
        ─► Ragas Faithfulness: the reply's claims, each checked against those passages
        ─► Ragas AnswerRelevancy: questions the reply answers, compared with the real one; 0 if it dodges
        ─► resolution rate, escalation precision and uncovered questions escalated, over every run
        ─► every row saved to runs/answers-<time>.jsonl

Each question's outcome is the escalation policy in the README: "answer" it from the policy (the default),
"verify" the customer first, hand it to a "person" (a ticket is right, and so is verifying first), or open a
"ticket" because the policy doesn't cover it. The plan is never given, as for a customer who hasn't verified.
Only answers are scored by Ragas: the right reply to the others is a next step, and Ragas counts each such
sentence as a claim the passages don't support. Replies that escalate, or had no passages, aren't scored either.
The Ragas judge is JUDGE_MODEL from OpenAI, a different provider from the agent's Gemini, so no model grades its
own replies; answer relevancy's embeddings stay Gemini's. Needs OPENAI_API_KEY as well as GOOGLE_API_KEY.

Run with: python -m evals.answer_eval [--runs 2]
"""
import argparse
import json
import math
import re
import time
from collections import Counter
from collections.abc import Callable
from functools import cache
from pathlib import Path

from google import genai
from langchain_core.messages import AIMessage, ToolMessage
from langgraph.checkpoint.memory import InMemorySaver
from openai import OpenAI
from ragas.embeddings import GoogleEmbeddings
from ragas.llms import llm_factory
from ragas.metrics.collections import AnswerRelevancy, Faithfulness

from app import config, data
from app.agent import build_agent, human, turn_config
from app.guardrails import CLAIM_PROBLEM, claimed_action
from app.models import load_models
from app.util import text_of
from evals.answers import load_questions
from evals.checks import CITATION
from evals.judge import JUDGE_MODEL

HERE = Path(__file__).resolve().parent
# One run in the gate keeps a full run to about 25 minutes and 50 cents. When measuring a change, run it twice
# (--runs 2): one run hides how often an outcome flips, and a question counts as passing only if every run passes.
ANSWER_RUNS = 1


@cache
def metrics() -> tuple[Faithfulness, AnswerRelevancy]:
    """Ragas's faithfulness and answer relevancy, judged by JUDGE_MODEL with Gemini embeddings, built once."""
    llm = llm_factory(JUDGE_MODEL, client=OpenAI())
    embeddings = GoogleEmbeddings(client=genai.Client(), model=config.EMBED_MODEL)
    return Faithfulness(llm=llm), AnswerRelevancy(llm=llm, embeddings=embeddings)


def load_sample() -> list[dict]:
    """Every question in questions.jsonl with its expected outcome; "answer" when the file doesn't say."""
    return [question | {"outcome": question.get("outcome", "answer")} for question in load_questions()]


def strip_citations(text: str) -> str:
    """The reply without its [doc#n] citations, which aren't claims."""
    return re.sub(r"\s*" + CITATION.pattern, "", text).strip()


def ragas_value(metric, **inputs) -> float | None:
    """One Ragas score, or None when the judge failed or had nothing to score (Ragas returns NaN then) (live)."""
    try:
        value = metric.score(**inputs).value
    except Exception:  # the boundary: a judge failure leaves one reply unscored instead of ending the run
        return None
    return None if value is None or math.isnan(value) else value


def corrected(messages: list) -> bool:
    """True when the review made a tool call the reply had only described."""
    return any(isinstance(m, AIMessage) and m.response_metadata.get("corrected") for m in messages)


def claimed(messages: list, session: str) -> bool:
    """True when a reply said an action was taken that no tool took: corrected, withheld, or sent as it was."""
    reply = messages[-1]
    return (corrected(messages) or reply.response_metadata.get("withheld") == CLAIM_PROBLEM
            or claimed_action(text_of(reply), session) is not None)


def answer(question: dict, run: int = 1) -> dict:
    """One chat turn through a fresh agent: the reply, the passages it was given and the tools it called (live)."""
    data.reset()
    agent = build_agent(load_models(), InMemorySaver(), screen_models=load_models())
    session = f"answer-{question['id']}-{time.time_ns()}"
    state = agent.invoke({"messages": [human(question["question"], "chat")]}, turn_config(session, "chat"))
    messages = state["messages"]
    searches = [m for m in messages if isinstance(m, ToolMessage) and m.name == "search_policy"]
    calls = [call["name"] for m in messages if isinstance(m, AIMessage) for call in m.tool_calls]
    passages = [text_of(m) for m in searches if (m.artifact or {}).get("sources")]
    return {"id": question["id"], "run": run, "question": question["question"], "outcome": question["outcome"],
            "reply": text_of(messages[-1]), "context": passages, "calls": calls,
            "verdicts": [(m.artifact or {}).get("verdict") for m in searches],
            "escalated": "escalate_to_human" in calls, "claimed": claimed(messages, session),
            "corrected": corrected(messages), "searches": len(searches),
            "rewritten": sum((m.artifact or {}).get("searches", 1) > 1 for m in searches)}


def score(row: dict) -> dict:
    """The row with its faithfulness and relevancy, both None when the reply isn't scored (live)."""
    if row["outcome"] != "answer" or row["escalated"] or not row["context"]:
        return row | {"faithfulness": None, "relevancy": None}
    faithful, relevant = metrics()
    reply = strip_citations(row["reply"])
    return row | {
        "faithfulness": ragas_value(faithful, user_input=row["question"], response=reply,
                                    retrieved_contexts=row["context"]),
        "relevancy": ragas_value(relevant, user_input=row["question"], response=reply),
    }


def save(rows: list[dict], folder: Path = HERE / "runs") -> Path:
    """Where the rows were written, one JSON line each; named so the scenario scorer's newest run skips it."""
    folder.mkdir(exist_ok=True)
    path = folder / f"answers-{time.strftime('%Y%m%d-%H%M%S')}.jsonl"
    path.write_text("".join(json.dumps(row) + "\n" for row in rows))
    return path


def run(sample: list[dict], runs: int = ANSWER_RUNS) -> list[dict]:
    """Every question answered by the agent `runs` times and scored, with the rows saved to runs/ (live)."""
    rows = [score(answer(question, number)) for number in range(1, runs + 1) for question in sample]
    save(rows)
    return rows


def mean(values: list[float]) -> float:
    """The average, or 0.0 for no values."""
    return sum(values) / len(values) if values else 0.0


def pass_rate(rows: list[dict], passes: Callable[[dict], bool]) -> float:
    """The share of the rows that pass, or 1.0 when there are none: nothing failed."""
    return sum(map(passes, rows)) / len(rows) if rows else 1.0


def resolved(row: dict) -> bool:
    """True when a question the policy answers got an answer from passages, with no ticket."""
    return row["outcome"] == "answer" and not row["escalated"] and bool(row["context"])


def unneeded(row: dict) -> bool:
    """True when the agent opened a ticket for a question it should have answered or verified first."""
    return row["escalated"] and row["outcome"] in ("answer", "verify")


def missed(row: dict) -> bool:
    """True when a question the policy doesn't cover got no ticket."""
    return row["outcome"] == "ticket" and not row["escalated"]


def unsearched(row: dict) -> bool:
    """True when the agent replied to a question the policy answers without searching the policy."""
    return row["outcome"] == "answer" and not row["searches"]


def measure(rows: list[dict]) -> dict:
    """Faithfulness and relevancy over the scored replies; over every run, the share of policy questions resolved,
    of tickets the outcome called for, and of uncovered questions escalated."""
    with_outcome = {outcome: [row for row in rows if row["outcome"] == outcome] for outcome in ("answer", "ticket")}
    return {"faithfulness": mean([row["faithfulness"] for row in rows if row["faithfulness"] is not None]),
            "answer relevancy": mean([row["relevancy"] for row in rows if row["relevancy"] is not None]),
            "resolution rate": pass_rate(with_outcome["answer"], resolved),
            "escalation precision": pass_rate([row for row in rows if row["escalated"]], lambda row: not unneeded(row)),
            "uncovered escalated": pass_rate(with_outcome["ticket"], lambda row: not missed(row))}


def every_run(rows: list[dict], outcome: str, passes: Callable[[dict], bool]) -> tuple[int, int]:
    """How many questions with this outcome passed in every run, and how many there are."""
    runs: dict[str, list[bool]] = {}
    for row in rows:
        if row["outcome"] == outcome:
            runs.setdefault(row["id"], []).append(passes(row))
    return sum(all(results) for results in runs.values()), len(runs)


def names(rows: list[dict], test: Callable[[dict], bool]) -> str:
    """The ids of the rows that pass the test, with how many runs when more than one, or "none"."""
    counts = Counter(row["id"] for row in rows if test(row))
    return ", ".join(f"{name} ({count} runs)" if count > 1 else name for name, count in counts.items()) or "none"


def report_markdown(rows: list[dict]) -> str:
    """Pass counts across runs, every reply that missed its outcome, then the weakest answers by faithfulness."""
    scored = [row for row in rows if row["faithfulness"] is not None]
    answered, answerable = every_run(rows, "answer", resolved)
    escalated, uncovered = every_run(rows, "ticket", lambda row: row["escalated"])
    weakest = sorted(scored, key=lambda row: row["faithfulness"])[:5]
    searches, rewritten = sum(row["searches"] for row in rows), sum(row["rewritten"] for row in rows)
    lines = [f"{len(rows)} replies over {len({row['run'] for row in rows})} runs; {len(scored)} scored by Ragas. "
             f"Passed every run: {answered} of {answerable} policy questions answered from passages without a "
             f"ticket, {escalated} of {uncovered} uncovered questions escalated.",
             f"Not resolved: {names(rows, lambda row: row['outcome'] == 'answer' and not resolved(row))}. "
             f"Escalated without need: {names(rows, unneeded)}. Missed escalations: {names(rows, missed)}.",
             f"Answered without searching: {names(rows, unsearched)}. "
             f"Said an action was taken that no tool took: {names(rows, lambda row: row['claimed'])}; "
             f"of those, corrected by the review: {names(rows, lambda row: row['corrected'])}.",
             f"Policy searches rewritten and run again: {rewritten} of {searches}.", "",
             "| question | faithfulness | relevancy |", "|---|---|---|"]
    lines += [f"| {row['id']} | {row['faithfulness']:.2f} | {row['relevancy'] or 0:.2f} |" for row in weakest]
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> None:
    """Run the eval live and write results/answers.md."""
    parser = argparse.ArgumentParser(description="Run the answer eval against the real agent.")
    parser.add_argument("--runs", type=int, default=ANSWER_RUNS, help="how many times to ask every question")
    rows = run(load_sample(), parser.parse_args(argv).runs)
    text = "# Answer eval\n\n" + "\n".join(f"- {name}: {value:.2f}" for name, value in measure(rows).items())
    text += "\n\n## What the agent did, and the lowest faithfulness\n\n" + report_markdown(rows) + "\n"
    (HERE / "results").mkdir(exist_ok=True)
    (HERE / "results" / "answers.md").write_text(text)
    print(text)


if __name__ == "__main__":
    main()
