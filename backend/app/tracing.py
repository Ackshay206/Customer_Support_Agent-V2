"""LangSmith tracing with customer details masked.

LangChain traces every turn on its own when LANGSMITH_TRACING=true. Each turn's config adds this
tracer instead, so emails and PINs are masked before anything leaves the server.
"""
import re
from functools import cache

from langchain_core.tracers import LangChainTracer
from langsmith import Client
from langsmith.anonymizer import create_anonymizer
from langsmith.utils import tracing_is_enabled

EMAIL = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
PIN_IN_TEXT = re.compile(r"(\bpin\b\W{0,4}(?:is\W{1,3})?)\d{4,8}", re.IGNORECASE)


def mask(value: str, path: list[str | int]) -> str:
    """The value with emails and PINs replaced; a field named pin is replaced whole."""
    if path and str(path[-1]).lower() == "pin":
        return "<pin>"
    return PIN_IN_TEXT.sub(r"\1<pin>", EMAIL.sub("<email>", value))


@cache
def masking_tracer() -> LangChainTracer:
    """The tracer that masks runs before sending them to LangSmith, built once."""
    return LangChainTracer(client=Client(anonymizer=create_anonymizer(mask)))


def trace_callbacks() -> list[LangChainTracer]:
    """The masking tracer when tracing is on, otherwise nothing."""
    return [masking_tracer()] if tracing_is_enabled() else []
