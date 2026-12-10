"""Unit tests never send traces, even when backend/.env turns LangSmith tracing on."""
import os

for name in ("LANGSMITH_TRACING", "LANGSMITH_TRACING_V2", "LANGCHAIN_TRACING_V2"):
    os.environ[name] = "false"
