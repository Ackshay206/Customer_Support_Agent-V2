"""Tests for the OpenTelemetry spans: one per model attempt, and a turn's spans inside its request's trace."""
import pytest
from fastapi.testclient import TestClient
from langchain_core.messages import HumanMessage
from langgraph.checkpoint.memory import InMemorySaver
from opentelemetry import trace
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
from opentelemetry.trace import StatusCode

from app import data, limits, models
from app.agent import build_agent
from app.server import create_app
from app.telemetry import start_telemetry
from tests.fakes import BrokenModel, FakeModel, ai


@pytest.fixture(scope="module")
def exporter():
    # The global provider can be set once per process; unit tests set it nowhere else.
    collected = InMemorySpanExporter()
    provider = TracerProvider()
    provider.add_span_processor(SimpleSpanProcessor(collected))
    trace.set_tracer_provider(provider)
    return collected


@pytest.fixture
def spans(exporter, monkeypatch):
    exporter.clear()
    data.reset()
    limits.HITS.clear()
    monkeypatch.setattr(models, "emit", lambda event: None)
    monkeypatch.setattr(models.time, "sleep", lambda seconds: None)
    return exporter


def test_telemetry_stays_off_without_an_endpoint(monkeypatch):
    monkeypatch.delenv("OTEL_EXPORTER_OTLP_ENDPOINT", raising=False)
    assert start_telemetry() is False


def test_a_model_call_is_one_span_with_its_model_and_tokens(spans):
    models.call_model([("fake", FakeModel(responses=[ai("hi")]))], [HumanMessage(content="hi")], "assistant")
    [span] = spans.get_finished_spans()
    assert span.name == "model assistant"
    assert span.attributes["gen_ai.request.model"] == "fake"
    assert (span.attributes["gen_ai.usage.input_tokens"], span.attributes["gen_ai.usage.output_tokens"]) == (10, 5)


def test_each_failed_attempt_is_an_error_span(spans):
    models.call_model([("broken", BrokenModel("503 unavailable"))], [HumanMessage(content="hi")], "assistant")
    finished = spans.get_finished_spans()
    assert [span.attributes["lumen.attempt"] for span in finished] == [1, 2, 3]
    assert {span.status.status_code for span in finished} == {StatusCode.ERROR}


def test_a_turns_spans_join_its_requests_trace(spans):
    agent = build_agent([("fake", FakeModel(responses=[ai("Hello!")]))], InMemorySaver())
    client = TestClient(create_app(agent, save_trace=lambda *args: None, load_traces=lambda session_id: []))
    client.post("/chat", json={"session_id": "s-telemetry-01", "text": "hi"})
    named = {span.name: span for span in spans.get_finished_spans()}
    request, turn, model = named["POST /chat"], named["chat turn"], named["model assistant"]
    # The turn runs in its own thread, so these parents hold only if the thread got the request's context.
    assert turn.parent.span_id == request.context.span_id
    assert model.parent.span_id == turn.context.span_id
