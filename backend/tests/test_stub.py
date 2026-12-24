"""Tests for the load test's stand-in models: they follow their script through the real agent, instantly here."""
import math

import pytest
from langchain_core.messages import HumanMessage, ToolMessage
from langgraph.checkpoint.memory import InMemorySaver

from app import config, data, db, models, rag
from app.agent import ask, build_agent, turn_config
from app.guardrails import Screen
from app.stub import StubChatModel, StubEmbeddings, next_message
from app.tools import TOOLS

TOOL_NAMES = [tool.name for tool in TOOLS]
CREDIT_MESSAGE = "I was charged twice. My email is ava@acme.test and my PIN is 1111."


@pytest.fixture(autouse=True)
def no_waiting(monkeypatch):
    monkeypatch.setattr(config, "STUB_MODEL_SECONDS", 0)
    monkeypatch.setattr(config, "STUB_EMBED_SECONDS", 0)
    data.reset()


@pytest.fixture
def fresh_models():
    models.load_models.cache_clear()
    yield
    models.load_models.cache_clear()


def test_the_screen_lets_every_message_through():
    screener = StubChatModel().with_structured_output(Screen, include_raw=True)
    verdict = screener.invoke([HumanMessage(content="hi")])["parsed"]
    assert verdict == Screen(injection=False, harmful=False, reason="stub")


def test_the_grader_accepts_every_search():
    grader = StubChatModel().with_structured_output(rag.Grade, include_raw=True)
    assert grader.invoke([HumanMessage(content="passages")])["parsed"].verdict == "answers"


def test_a_question_is_searched_then_answered_citing_the_first_passage():
    question = HumanMessage(content="How do refunds work?")
    call = next_message([question], TOOL_NAMES).tool_calls[0]
    assert (call["name"], call["args"]) == ("search_policy", {"query": "How do refunds work?"})
    passages = ToolMessage(content="Policy passages:\n\n[billing#2] Text.\n\n[refunds#1] Text.",
                           tool_call_id=call["id"], name="search_policy")
    assert next_message([question, passages], TOOL_NAMES).content == "Here is what our policy says [billing#2]."


def test_an_email_and_pin_get_a_credit_through_the_real_guard(monkeypatch):
    hits = [{"id": "refunds-and-credits#3", "doc": "refunds-and-credits", "section": "Duplicate charges",
             "tier": "all", "text": "Duplicates are credited in full.", "score": 1.0}]
    monkeypatch.setattr(rag, "embed_query", lambda text: [1.0])
    monkeypatch.setattr(db, "search_chunks", lambda embedding, tier, k: hits)
    monkeypatch.setattr(rag, "load_models", lambda: [("stub", StubChatModel())])
    agent = build_agent([("stub", StubChatModel())], InMemorySaver(), screen_models=[("stub", StubChatModel())])
    reply = ask(agent, "s-stub-0001", CREDIT_MESSAGE)
    assert reply == "Done: a $20 credit is on your account, reference CR-1042."
    assert [entry["kind"] for entry in data.session_log("s-stub-0001")] == ["credit"]
    # The search really ran: the real tool refuses a keyword query, which would skip it and shorten the turn.
    messages = agent.get_state(turn_config("s-stub-0001")).values["messages"]
    searches = [m for m in messages if isinstance(m, ToolMessage) and m.name == "search_policy"]
    assert searches and searches[0].artifact["sources"]


def test_every_text_gets_the_same_unit_vector():
    first, second = StubEmbeddings().embed_documents(["a refund", "a cancellation"])
    assert first == second == StubEmbeddings().embed_query("anything")
    assert len(first) == config.EMBED_DIMS
    assert math.isclose(sum(value * value for value in first), 1.0)


def test_stub_models_replace_both_real_models(monkeypatch, fresh_models):
    monkeypatch.setattr(config, "STUB_MODELS", True)
    assert [name for name, _ in models.load_models()] == ["stub"]
