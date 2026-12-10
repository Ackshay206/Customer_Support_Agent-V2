"""Offline evaluations. Their traces go to their own LangSmith project and are sent before the script exits."""
import atexit
import os

from langchain_core.tracers.langchain import wait_for_all_tracers

from app.config import LANGSMITH_EVAL_PROJECT

os.environ["LANGSMITH_PROJECT"] = LANGSMITH_EVAL_PROJECT
atexit.register(wait_for_all_tracers)
