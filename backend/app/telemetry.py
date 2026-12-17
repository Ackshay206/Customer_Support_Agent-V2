"""OpenTelemetry: where each turn's time goes, as spans sent over OTLP to Jaeger (or any collector) when
OTEL_EXPORTER_OTLP_ENDPOINT is set. Unset, every span is a no-op that costs nothing.

    POST /chat (FastAPI's own spans) ─► chat turn ─┬─ model screen, model assistant, model grade, ...
                                                   ├─ policy search ─► embedding call (HTTP), SELECT (psycopg)
                                                   └─ checkpoint and trace writes (psycopg)

LangSmith shows what the agent decided and why; these spans show the waits around it: the database, the
connection pool, other HTTP calls and the server's own work.
"""
import os

from opentelemetry import trace
from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
from opentelemetry.instrumentation.httpx import HTTPX2ClientInstrumentor, HTTPXClientInstrumentor
from opentelemetry.instrumentation.psycopg import PsycopgInstrumentor
from opentelemetry.sdk.resources import SERVICE_NAME, Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor


def start_telemetry() -> bool:
    """True after pointing spans at the OTLP endpoint and tracing HTTP calls and queries; False when none is set."""
    if not os.getenv("OTEL_EXPORTER_OTLP_ENDPOINT"):
        return False
    service = os.getenv("OTEL_SERVICE_NAME") or "lumen-api"
    provider = TracerProvider(resource=Resource.create({SERVICE_NAME: service}))
    provider.add_span_processor(BatchSpanProcessor(OTLPSpanExporter()))
    trace.set_tracer_provider(provider)
    HTTPXClientInstrumentor().instrument()
    # The Gemini SDK sends its calls through httpx2, a fork of httpx with its own import name.
    HTTPX2ClientInstrumentor().instrument()
    PsycopgInstrumentor().instrument()
    return True
