"""Policy search as a small graph (the course's W05b.2 loop): search, check the passages answer the question,
and when they fall short, search once more with a question rewritten around what's missing.

    retrieve ─┬─ search failed ─────────────────► unavailable
              ├─ best < MIN_SCORE ──────────────► below_threshold (no model call)
              ├─ a later search adds nothing ───► the last verdict stands
              └─► grade ─┬─ answers, or MAX_SEARCHES run ─► END
                         └─ partial | none ─► rewrite (plan + what's missing) ─► retrieve
"""
import time
from functools import cache
from typing import Literal, TypedDict
from uuid import uuid4

from langchain_core.embeddings import Embeddings
from langchain_core.messages import HumanMessage
from langchain_core.runnables import RunnableConfig
from langchain_google_genai import GoogleGenerativeAIEmbeddings
from langgraph.graph import END, START, StateGraph
from langgraph.graph.state import CompiledStateGraph
from langsmith import traceable
from opentelemetry import trace
from pydantic import BaseModel

from app import db
from app.config import (
    EMBED_DIMS, EMBED_MODEL, GRADE_LABEL, MAX_SEARCHES, MIN_SCORE, REWRITE_LABEL, STUB_MODELS, TOP_K,
)
from app.models import call_model, load_models
from app.prompts import GRADE_PROMPT, REWRITE_PROMPT
from app.stub import StubEmbeddings
from app.util import emit, text_of

TRACER = trace.get_tracer(__name__)


class Grade(BaseModel):
    """The grader's verdict on whether the passages answer the question, a one-line reason, and what's missing."""
    verdict: Literal["answers", "partial", "none"]
    reason: str
    missing: str = ""


class SearchState(TypedDict, total=False):
    """One policy search: the question, the plan, every passage found so far and the latest verdict."""
    question: str
    tier: str
    query: str
    hits: list[dict]
    fresh: bool
    verdict: str
    reason: str
    missing: str
    searches: int


@cache
def embedder() -> Embeddings:
    """The Gemini embedding model, or the stand-in under STUB_MODELS, built once."""
    if STUB_MODELS:
        return StubEmbeddings()
    return GoogleGenerativeAIEmbeddings(model=EMBED_MODEL, output_dimensionality=EMBED_DIMS)


def embed_query(text: str) -> list[float]:
    """The embedding of a customer's question."""
    return embedder().embed_query(text, task_type="RETRIEVAL_QUERY")


def embed_documents(texts: list[str]) -> list[list[float]]:
    """The embeddings of policy passages, in the same order."""
    return embedder().embed_documents(texts, task_type="RETRIEVAL_DOCUMENT")


def as_documents(hits: list[dict]) -> dict:
    """The passages in the shape LangSmith shows as retrieved documents."""
    return {"documents": [
        {"page_content": hit["text"], "type": "Document", "metadata": {"id": hit["id"], "score": hit["score"]}}
        for hit in hits
    ]}


@traceable(run_type="retriever", name="retrieve_policies", process_outputs=as_documents)
def retrieve(query: str, tier: str) -> list[dict]:
    """The TOP_K passages closest to the query, best first: every plan's when the plan is unknown ("all")."""
    return db.search_chunks(embed_query(query), tier, TOP_K)


def format_passages(hits: list[dict]) -> str:
    """The passages as text for a model, each headed by the id the agent cites."""
    return "\n\n".join(f"[{hit['id']}] {hit['text']}" for hit in hits)


def plan_of(tier: str) -> str:
    """The customer's plan as the grader and the rewrite read it."""
    return "not known yet" if tier == "all" else tier


def grade(query: str, passages: list[dict], tier: str = "all", config: RunnableConfig | None = None) -> Grade | None:
    """The grader's verdict on whether the passages answer the query, or None when no model gave one."""
    graders = [(name, model.with_structured_output(Grade, include_raw=True)) for name, model in load_models()]
    prompt = GRADE_PROMPT.format(query=query, plan=plan_of(tier), passages=format_passages(passages))
    result = call_model(graders, [HumanMessage(content=prompt)], "grade", config)
    # An unparsed reply has parsed=None: unchecked passages never count as support.
    return result["parsed"] if result else None


def rewrite_query(
    question: str, query: str, missing: str, tier: str, config: RunnableConfig | None = None
) -> str | None:
    """A new search question aimed at what the passages leave out, or None when no model wrote one."""
    prompt = REWRITE_PROMPT.format(question=question, query=query, missing=missing or "not said", plan=plan_of(tier))
    reply = call_model(load_models(), [HumanMessage(content=prompt)], "rewrite", config)
    text = text_of(reply).strip().strip('"').strip() if reply else ""
    return text or None


def threshold_problem(hits: list[dict]) -> str | None:
    """Why these passages are too weak to grade, or None when the best one clears MIN_SCORE."""
    if not hits:
        return "no passages for this plan"
    if hits[0]["score"] < MIN_SCORE:
        return f"best score {hits[0]['score']:.2f} is under {MIN_SCORE}"
    return None


def retrieve_step(state: SearchState) -> dict:
    """Run the current search and add its new passages; a failed or weak first search ends the search."""
    query = state.get("query") or state["question"]
    earlier = state.get("hits", [])
    update = {"searches": state.get("searches", 0) + 1, "fresh": False}
    try:
        found = retrieve(query, state["tier"])
    except Exception as error:  # the boundary: the embedding service or the database is down
        failed = {"verdict": "unavailable", "reason": f"search failed ({type(error).__name__})"}
        return update if earlier else update | failed
    problem = threshold_problem(found)
    if problem:
        return update if earlier else update | {"hits": found, "verdict": "below_threshold", "reason": problem}
    known = {hit["id"] for hit in earlier}
    new = [hit for hit in found if hit["id"] not in known]
    return update | {"hits": earlier + new, "fresh": bool(new)}


def grade_step(state: SearchState, config: RunnableConfig) -> dict:
    """The grader's verdict on every passage so far, shown in the chat as a check step."""
    step = {"type": "step", "id": f"grade-{uuid4().hex[:8]}", "kind": "check", "label": GRADE_LABEL}
    emit(step | {"status": "running"})
    started = time.monotonic()
    graded = grade(state["question"], state["hits"], tier=state["tier"], config=config)
    verdict = graded.verdict if graded else "unavailable"
    emit(step | {"status": "done", "ms": int((time.monotonic() - started) * 1000), "detail": verdict})
    if graded is None:
        return {"verdict": verdict, "reason": "no model could grade the passages"}
    return {"verdict": verdict, "reason": graded.reason, "missing": graded.missing}


def rewrite_step(state: SearchState, config: RunnableConfig) -> dict:
    """A rewritten search, shown in the chat with the new question; no query when no model wrote one."""
    step = {"type": "step", "id": f"rewrite-{uuid4().hex[:8]}", "kind": "check", "label": REWRITE_LABEL}
    emit(step | {"status": "running"})
    started = time.monotonic()
    query = rewrite_query(state["question"], state.get("query") or state["question"], state.get("missing", ""),
                          state["tier"], config)
    label = f'Searching again: "{query}"' if query else REWRITE_LABEL
    emit(step | {"status": "done", "ms": int((time.monotonic() - started) * 1000), "label": label,
                 "detail": "rewritten" if query else "unavailable"})
    return {"query": query}


def after_retrieve(state: SearchState) -> Literal["grade", "__end__"]:
    """Grade only when the search added passages."""
    return "grade" if state["fresh"] else END


def after_grade(state: SearchState) -> Literal["rewrite", "__end__"]:
    """Search again only when the passages fall short and MAX_SEARCHES isn't reached."""
    if state["verdict"] in ("answers", "unavailable") or state["searches"] >= MAX_SEARCHES:
        return END
    return "rewrite"


def after_rewrite(state: SearchState) -> Literal["retrieve", "__end__"]:
    """Run the rewritten search, or stop with the verdict so far when there is none."""
    return "retrieve" if state.get("query") else END


def build_search() -> CompiledStateGraph:
    """The policy search graph; no checkpointer, so a search never writes to the conversation's store."""
    builder = StateGraph(SearchState)
    builder.add_node("retrieve", retrieve_step)
    builder.add_node("grade", grade_step)
    builder.add_node("rewrite", rewrite_step)
    builder.add_edge(START, "retrieve")
    builder.add_conditional_edges("retrieve", after_retrieve)
    builder.add_conditional_edges("grade", after_grade)
    builder.add_conditional_edges("rewrite", after_rewrite)
    return builder.compile(checkpointer=False, name="policy_search")


POLICY_SEARCH = build_search()


def outcome(hits: list[dict], verdict: str, reason: str, searches: int = 1) -> dict:
    """The search result as a plain dict; best is the top score, or None when nothing was found."""
    best = max((hit["score"] for hit in hits), default=None)
    return {"hits": hits, "verdict": verdict, "reason": reason, "best": best, "searches": searches}


def search(query: str, tier: str, config: RunnableConfig | None = None) -> dict:
    """The passages this tier can see for the query and the grader's verdict, after at most MAX_SEARCHES searches."""
    with TRACER.start_as_current_span("policy search", attributes={"lumen.tier": tier}) as span:
        final = POLICY_SEARCH.invoke({"question": query, "tier": tier}, config)
        span.set_attributes({"lumen.verdict": final["verdict"], "lumen.searches": final["searches"]})
    return outcome(final.get("hits", []), final["verdict"], final["reason"], final["searches"])
