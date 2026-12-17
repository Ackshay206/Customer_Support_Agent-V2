"""Tests for policy search: the score threshold, each grader verdict, the tier filter and failures."""
import os

import pytest
from langgraph.checkpoint.memory import InMemorySaver
from psycopg_pool import PoolTimeout

from app import db, rag, tools
from app.agent import build_agent
from app.events import turn_events
from app.prompts import GAP_NOTE, PARTIAL_NOTE, SEARCH_DOWN_NOTE
from app.stub import StubEmbeddings
from tests.fakes import FakeModel, ai

# Relative to the threshold, so these tests keep passing when the retrieval eval moves it.
GOOD = rag.MIN_SCORE + 0.05
WEAK = rag.MIN_SCORE - 0.05


def hit(chunk_id: str, section: str, score: float) -> dict:
    """A row shaped like the ones db.search_chunks returns."""
    doc = chunk_id.split("#")[0]
    return {"id": chunk_id, "doc": doc, "section": section, "tier": "all", "text": f"Text of {chunk_id}.",
            "score": score}


HITS = [
    hit("billing#double-charges", "Double charges", GOOD + 0.1),
    hit("refunds-and-credits#duplicate-charges", "Duplicate charges", GOOD),
]


def refuse_to_grade(*args, **kwargs):
    """A grader stand-in that fails the test if the search reaches it."""
    raise AssertionError("the grader must not run")


def fake_search(monkeypatch, hits: list[dict], graded: rag.Grade | None = None) -> list[str]:
    """Replace the embedding, the database and the grader; returns the tiers the database was asked for."""
    tiers = []

    def search_chunks(embedding, tier, k):
        tiers.append(tier)
        return hits

    monkeypatch.setattr(rag, "embed_query", lambda text: [0.1, 0.2])
    monkeypatch.setattr(db, "search_chunks", search_chunks)
    monkeypatch.setattr(rag, "grade", lambda query, passages, **kwargs: graded)
    monkeypatch.setattr(rag, "rewrite_query", lambda *args, **kwargs: "a clearer question")
    return tiers


def search(query: str = "I was charged twice", tier: str = "pro", **configurable):
    """Invoke search_policy the way the graph does and return its ToolMessage."""
    call = {"type": "tool_call", "id": "c1", "name": "search_policy", "args": {"query": query, "tier": tier}}
    return tools.search_policy.invoke(call, config={"configurable": {"thread_id": "s1", **configurable}})


def test_below_min_score_returns_gap_without_grading(monkeypatch):
    fake_search(monkeypatch, [hit("billing#double-charges", "Double charges", WEAK)])
    monkeypatch.setattr(rag, "grade", refuse_to_grade)
    message = search()
    assert message.content.startswith(GAP_NOTE)
    assert message.artifact["verdict"] == "below_threshold"
    assert message.artifact["best"] == WEAK
    assert message.artifact["sources"] == []


def test_no_hits_returns_gap(monkeypatch):
    fake_search(monkeypatch, [])
    monkeypatch.setattr(rag, "grade", refuse_to_grade)
    message = search()
    assert message.content.startswith(GAP_NOTE)
    assert message.artifact["verdict"] == "below_threshold"
    assert message.artifact["best"] is None


def test_grader_none_returns_gap(monkeypatch):
    fake_search(monkeypatch, HITS, rag.Grade(verdict="none", reason="about refunds, not the question"))
    message = search()
    assert message.content.startswith(GAP_NOTE)
    assert message.artifact["verdict"] == "none"
    assert message.artifact["reason"] == "about refunds, not the question"
    assert message.artifact["sources"] == []


def test_grader_partial_adds_the_partial_note(monkeypatch):
    reason = "covers the refund but not when it arrives"
    fake_search(monkeypatch, HITS, rag.Grade(verdict="partial", reason=reason))
    message = search()
    assert "[billing#double-charges]" in message.content
    assert message.content.endswith(PARTIAL_NOTE.format(reason=reason))
    assert message.artifact["verdict"] == "partial"


def test_grader_answers_returns_passages_with_ids(monkeypatch):
    fake_search(monkeypatch, HITS, rag.Grade(verdict="answers", reason="says how double charges are refunded"))
    message = search()
    assert "[billing#double-charges] " in message.content
    assert "Text of refunds-and-credits#duplicate-charges." in message.content
    assert message.artifact["sources"] == [
        {"id": "billing#double-charges", "doc": "billing", "section": "Double charges", "score": GOOD + 0.1},
        {"id": "refunds-and-credits#duplicate-charges", "doc": "refunds-and-credits",
         "section": "Duplicate charges", "score": GOOD},
    ]
    assert message.artifact["verdict"] == "answers"
    assert message.artifact["best"] == GOOD + 0.1
    assert "failed" not in message.artifact


def test_embedding_failure_returns_search_down_and_failed(monkeypatch):
    fake_search(monkeypatch, HITS)

    def broken_embedding(text):
        raise RuntimeError("503 Gemini unavailable")

    monkeypatch.setattr(rag, "embed_query", broken_embedding)
    monkeypatch.setattr(rag, "grade", refuse_to_grade)
    message = search()
    assert message.content == SEARCH_DOWN_NOTE
    assert message.artifact["failed"] is True
    assert message.artifact["verdict"] == "unavailable"


def test_database_failure_returns_search_down_and_failed(monkeypatch):
    fake_search(monkeypatch, HITS)

    def broken_database(embedding, tier, k):
        raise ConnectionError("database unreachable")

    monkeypatch.setattr(db, "search_chunks", broken_database)
    message = search()
    assert message.content == SEARCH_DOWN_NOTE
    assert message.artifact["failed"] is True


def test_grader_unavailable_returns_search_down(monkeypatch):
    fake_search(monkeypatch, HITS, graded=None)
    message = search()
    assert message.content == SEARCH_DOWN_NOTE
    assert message.artifact["failed"] is True
    assert message.artifact["verdict"] == "unavailable"


def test_unknown_tier_searches_all(monkeypatch):
    tiers = fake_search(monkeypatch, HITS, rag.Grade(verdict="answers", reason="ok"))
    search(tier="gold")
    assert tiers == ["all"]


def test_plan_names_match_in_any_case(monkeypatch):
    tiers = fake_search(monkeypatch, HITS, rag.Grade(verdict="answers", reason="ok"))
    search(tier=" Pro ")
    assert tiers == ["pro"]


def test_grading_shows_a_check_step_with_the_verdict(monkeypatch):
    fake_search(monkeypatch, HITS, rag.Grade(verdict="answers", reason="all of it"))
    events = []
    monkeypatch.setattr(rag, "emit", events.append)
    search()
    running, done = events
    assert running["id"] == done["id"] and running["id"].startswith("grade-")
    assert running["type"] == done["type"] == "step"
    assert running["kind"] == done["kind"] == "check"
    assert running["label"] == done["label"] == "Checking the passages answer the question"
    assert (running["status"], done["status"], done["detail"]) == ("running", "done", "answers")


def test_grade_reads_the_structured_verdict(monkeypatch):
    reply = ai(calls=[("Grade", {"verdict": "partial", "reason": "only the first half"})])
    monkeypatch.setattr(rag, "load_models", lambda: [("fake", FakeModel(responses=[reply]))])
    assert rag.grade("charged twice", HITS) == rag.Grade(verdict="partial", reason="only the first half")


def test_grade_counts_a_reply_that_does_not_parse_as_unavailable(monkeypatch):
    reply = ai(calls=[("Grade", {"verdict": "maybe", "reason": "unsure"})])
    monkeypatch.setattr(rag, "load_models", lambda: [("fake", FakeModel(responses=[reply]))])
    assert rag.grade("charged twice", HITS) is None


@pytest.fixture
def unreachable_database(monkeypatch):
    """Make the database unreachable; yields every pool that db.pool() created."""
    pools = []

    class UnreachablePool:
        """A ConnectionPool whose wait() times out, recording whether it was closed."""


        def __init__(self, conninfo, **kwargs):
            self.closed = False
            pools.append(self)

        def wait(self, timeout):
            raise PoolTimeout(f"couldn't get a connection after {timeout} sec")

        def close(self):
            self.closed = True

    monkeypatch.setenv("DATABASE_URL", "postgresql://db.unreachable.test/postgres")
    monkeypatch.setattr(db, "ConnectionPool", UnreachablePool)
    db.pool.cache_clear()
    yield pools
    db.pool.cache_clear()


def test_a_pool_that_cannot_connect_is_closed_before_the_error_is_raised(unreachable_database):
    with pytest.raises(PoolTimeout):
        db.pool()
    assert [pool.closed for pool in unreachable_database] == [True]


def test_search_with_the_database_down_is_unavailable_and_leaves_no_pool_open(unreachable_database, monkeypatch):
    monkeypatch.setattr(rag, "embed_query", lambda text: [0.1, 0.2])
    monkeypatch.setattr(rag, "grade", refuse_to_grade)
    for _ in range(2):
        assert rag.search("charged twice", "pro")["verdict"] == "unavailable"
    assert [pool.closed for pool in unreachable_database] == [True, True]


def test_vector_literal_formats_floats():
    assert db.vector_literal([0.1, -0.25, 3.0]) == "[0.1,-0.25,3.0]"


@pytest.mark.live
@pytest.mark.skipif(not os.getenv("LIVE"), reason="calls Gemini and Supabase; run with LIVE=1")
def test_live_search_finds_duplicate_charges():
    found = rag.search("charged twice this month", "pro")
    assert found["verdict"] in ("answers", "partial"), found["reason"]
    assert found["hits"][0]["id"] in {"refunds-and-credits#duplicate-charges", "billing#double-charges"}


def test_only_connections_idle_past_the_limit_are_tested(monkeypatch):
    tested = []
    monkeypatch.setattr(db.ConnectionPool, "check_connection", staticmethod(tested.append))
    fresh, idle = object(), object()
    db.note_returned(fresh)
    db.RETURNED[id(idle)] = db.time.monotonic() - db.config.IDLE_CHECK_SECONDS - 1
    db.check_if_idle(fresh)
    db.check_if_idle(idle)
    assert tested == [idle]


FREE = hit("free-plan#2", "Credits on Free", GOOD + 0.2)
PARTIAL = rag.Grade(verdict="partial", reason="nothing about downtime", missing="whether Free accounts get credits")
ANSWERS = rag.Grade(verdict="answers", reason="Free accounts have no credits")


def loop_search(monkeypatch, results: list, grades: list, rewritten: str | None = "Can Free accounts get credits?"):
    """Replace each search, grading and rewrite in turn (an Exception in results makes that search fail); returns
    what the fakes were asked."""
    seen = {"queries": [], "graded": [], "rewrites": []}
    found, verdicts = iter(results), iter(grades)

    def retrieve(query, tier):
        seen["queries"].append(query)
        result = next(found)
        if isinstance(result, Exception):
            raise result
        return result

    def grade(query, passages, **kwargs):
        seen["graded"].append([passage["id"] for passage in passages])
        return next(verdicts)

    def rewrite(question, query, missing, tier, config=None):
        seen["rewrites"].append({"question": question, "missing": missing, "tier": tier})
        return rewritten

    monkeypatch.setattr(rag, "retrieve", retrieve)
    monkeypatch.setattr(rag, "grade", grade)
    monkeypatch.setattr(rag, "rewrite_query", rewrite)
    return seen


def test_passages_that_fall_short_get_one_search_rewritten_around_whats_missing(monkeypatch):
    seen = loop_search(monkeypatch, [HITS, [FREE, *HITS]], [PARTIAL, ANSWERS])
    message = search("downtime credit", tier="free")
    assert seen["queries"] == ["downtime credit", "Can Free accounts get credits?"]
    assert seen["rewrites"] == [{"question": "downtime credit", "missing": "whether Free accounts get credits",
                                 "tier": "free"}]
    assert seen["graded"] == [[h["id"] for h in HITS], [h["id"] for h in HITS] + ["free-plan#2"]]
    assert "[free-plan#2] Text of free-plan#2." in message.content
    assert (message.artifact["verdict"], message.artifact["searches"]) == ("answers", 2)
    assert message.artifact["best"] == FREE["score"]


def test_passages_that_answer_are_not_searched_again(monkeypatch):
    seen = loop_search(monkeypatch, [HITS], [ANSWERS])
    message = search()
    assert (len(seen["queries"]), seen["rewrites"], message.artifact["searches"]) == (1, [], 1)


def test_the_search_stops_after_max_searches(monkeypatch):
    seen = loop_search(monkeypatch, [HITS, [FREE]], [PARTIAL, PARTIAL])
    message = search()
    assert len(seen["queries"]) == rag.MAX_SEARCHES == 2
    assert message.artifact["verdict"] == "partial"
    assert message.content.endswith(PARTIAL_NOTE.format(reason=PARTIAL.reason))


@pytest.mark.parametrize("second", [HITS, [hit("free-plan#2", "Credits on Free", WEAK)], RuntimeError("503")])
def test_a_second_search_with_nothing_new_to_grade_keeps_the_first_verdict(monkeypatch, second):
    seen = loop_search(monkeypatch, [HITS, second], [PARTIAL])
    message = search()
    assert (len(seen["queries"]), len(seen["graded"])) == (2, 1)
    assert message.artifact["verdict"] == "partial" and "failed" not in message.artifact
    assert "free-plan#2" not in message.content


def test_no_rewrite_ends_the_search_with_the_first_verdict(monkeypatch):
    seen = loop_search(monkeypatch, [HITS], [PARTIAL], rewritten=None)
    message = search()
    assert len(seen["queries"]) == 1 and message.artifact["verdict"] == "partial"


def test_the_rewrite_shows_a_check_step_with_the_new_question(monkeypatch):
    loop_search(monkeypatch, [HITS, [FREE]], [PARTIAL, ANSWERS])
    events = []
    monkeypatch.setattr(rag, "emit", events.append)
    search()
    running, done = [event for event in events if event["id"].startswith("rewrite-")]
    assert (running["kind"], running["status"], running["label"]) == ("check", "running", rag.REWRITE_LABEL)
    assert (done["status"], done["detail"]) == ("done", "rewritten")
    assert done["label"] == 'Searching again: "Can Free accounts get credits?"'


def test_rewrite_query_reads_the_models_question(monkeypatch):
    reply = ai('"Can Free accounts get credits?"')
    monkeypatch.setattr(rag, "load_models", lambda: [("fake", FakeModel(responses=[reply]))])
    assert rag.rewrite_query("downtime credit", "downtime credit", "credits on Free", "free") == \
        "Can Free accounts get credits?"


def test_the_grader_and_the_rewrite_read_the_plan_or_that_it_is_unknown():
    assert (rag.plan_of("free"), rag.plan_of("all")) == ("free", "not known yet")


def test_the_search_graphs_steps_and_model_traces_reach_the_chat(monkeypatch):
    monkeypatch.setattr(rag, "retrieve", lambda query, tier: HITS)
    graded = ai(calls=[("Grade", {"verdict": "answers", "reason": "says how double charges are credited"})])
    monkeypatch.setattr(rag, "load_models", lambda: [("fake", FakeModel(responses=[graded]))])
    replies = [ai(calls=[("search_policy", {"query": "charged twice"})]), ai("Here is the policy.")]
    agent = build_agent([("fake", FakeModel(responses=replies))], InMemorySaver())
    events = list(turn_events(agent, "s-stream", "Was I charged twice?"))
    assert any(e["type"] == "step" and e["id"].startswith("grade-") and e.get("detail") == "answers" for e in events)
    assert any(e["type"] == "trace" and e.get("label") == "grade" for e in events)
    assert "".join(e["text"] for e in events if e["type"] == "token") == "Here is the policy."


def test_stub_models_embed_with_the_stand_in(monkeypatch):
    monkeypatch.setattr(rag, "STUB_MODELS", True)
    rag.embedder.cache_clear()
    try:
        assert isinstance(rag.embedder(), StubEmbeddings)
    finally:
        rag.embedder.cache_clear()
