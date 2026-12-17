"""Answer eval: Ragas faithfulness and answer relevancy on replies from the real agent.

    questions.jsonl (answerable, every plan) ─► one chat turn each through the real agent (live)
        ─► the reply, and the passages search_policy gave the agent
        ─► Ragas Faithfulness: the reply's claims, each checked against those passages
        ─► Ragas AnswerRelevancy: questions the reply answers, compared with the real one; 0 if it dodges
        ─► every row saved to runs/answers-<time>.jsonl

Replies that escalate, or that had no passages to work from, aren't scored: there's nothing to be faithful to.
Nor are replies to questions the policy hands to a person ("to_person"): the right reply is a next step (verify,
then hand over), and Ragas counts each such sentence as a claim the passages don't support.
Escalations are counted instead: one is unneeded when the policy answers the question itself (no "to_person").
The judge is JUDGE_MODEL from OpenAI, a different provider from the agent's Gemini, so no model grades its own
replies; answer relevancy's embeddings stay Gemini's. Needs OPENAI_API_KEY as well as GOOGLE_API_KEY.

Run with: python -m evals.answer_eval
"""
import json
import math
import re
import time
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
from app.models import load_models
from app.util import text_of
from evals.answers import load_questions
from evals.checks import CITATION

HERE = Path(__file__).resolve().parent
# Another provider than the agent's, so the judge isn't grading its own model's replies; small and cheap.
JUDGE_MODEL = "gpt-4o-mini"


@cache
def metrics() -> tuple[Faithfulness, AnswerRelevancy]:
    """Ragas's faithfulness and answer relevancy, judged by JUDGE_MODEL with Gemini embeddings, built once."""
    llm = llm_factory(JUDGE_MODEL, client=OpenAI())
    embeddings = GoogleEmbeddings(client=genai.Client(), model=config.EMBED_MODEL)
    return Faithfulness(llm=llm), AnswerRelevancy(llm=llm, embeddings=embeddings)


def load_sample() -> list[dict]:
    """Every answerable question that any plan can see (no verification needed to answer it)."""
    return [question for question in load_questions() if question["expected"] and question["tier"] == "all"]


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


def answer(question: dict) -> dict:
    """One chat turn through a fresh agent: the reply, the passages it was given and whether it escalated (live)."""
    data.reset()
    agent = build_agent(load_models(), InMemorySaver(), screen_models=load_models())
    session = f"answer-{question['id']}-{int(time.time())}"
    state = agent.invoke({"messages": [human(question["question"], "chat")]}, turn_config(session, "chat"))
    searches = [m for m in state["messages"] if isinstance(m, ToolMessage) and m.name == "search_policy"]
    passages = [text_of(m) for m in searches if (m.artifact or {}).get("sources")]
    escalated = any(call["name"] == "escalate_to_human" for m in state["messages"] if isinstance(m, AIMessage)
                    for call in m.tool_calls)
    return {"id": question["id"], "question": question["question"], "reply": text_of(state["messages"][-1]),
            "context": passages, "escalated": escalated, "to_person": question.get("to_person", False),
            "searches": len(searches),
            "rewritten": sum((m.artifact or {}).get("searches", 1) > 1 for m in searches)}


def score(row: dict) -> dict:
    """The row with its faithfulness and relevancy, both None when the reply isn't scored (live)."""
    if row["escalated"] or row["to_person"] or not row["context"]:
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


def run(sample: list[dict]) -> list[dict]:
    """Every question answered by the agent and scored, with the rows saved to runs/ (live)."""
    rows = [score(answer(question)) for question in sample]
    save(rows)
    return rows


def mean(values: list[float]) -> float:
    """The average, or 0.0 for no values."""
    return sum(values) / len(values) if values else 0.0


def unneeded(row: dict) -> bool:
    """True when the reply escalated a question the policy answers itself."""
    return row["escalated"] and not row["to_person"]


def measure(rows: list[dict]) -> dict:
    """Mean faithfulness and relevancy over the replies that were scored, and the share escalated without need."""
    return {"faithfulness": mean([row["faithfulness"] for row in rows if row["faithfulness"] is not None]),
            "answer relevancy": mean([row["relevancy"] for row in rows if row["relevancy"] is not None]),
            "unneeded escalations": sum(unneeded(row) for row in rows) / len(rows) if rows else 0.0}


def report_markdown(rows: list[dict]) -> str:
    """How many replies were scored and which escalated, then the weakest ones by faithfulness."""
    scored = [row for row in rows if row["faithfulness"] is not None]
    handed_over = sum(row["to_person"] for row in rows)
    without_need = [row["id"] for row in rows if unneeded(row)]
    to_person = [row["id"] for row in rows if row["escalated"] and row["to_person"]]
    weakest = sorted(scored, key=lambda row: row["faithfulness"])[:5]
    searches, rewritten = sum(row["searches"] for row in rows), sum(row["rewritten"] for row in rows)
    lines = [f"{len(scored)} of {len(rows)} replies scored (not the {handed_over} asking for a person). "
             f"Escalated without need: {', '.join(without_need) or 'none'}; "
             f"escalated as the policy says: {', '.join(to_person) or 'none'}.",
             f"Policy searches rewritten and run again: {rewritten} of {searches}.", "",
             "| question | faithfulness | relevancy |", "|---|---|---|"]
    lines += [f"| {row['id']} | {row['faithfulness']:.2f} | {row['relevancy'] or 0:.2f} |" for row in weakest]
    return "\n".join(lines)


def main() -> None:
    """Run the eval live and write results/answers.md."""
    rows = run(load_sample())
    text = "# Answer eval\n\n" + "\n".join(f"- {name}: {value:.2f}" for name, value in measure(rows).items())
    text += "\n\n## Lowest faithfulness\n\n" + report_markdown(rows) + "\n"
    (HERE / "results").mkdir(exist_ok=True)
    (HERE / "results" / "answers.md").write_text(text)
    print(text)


if __name__ == "__main__":
    main()
