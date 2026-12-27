"""The LLM judge: grades a reply's wording against one plain-English criterion; code checks the facts.

A judge that is down or unparsable fails the run, so it never passes a scenario by accident. The judge is
JUDGE_MODEL from OpenAI, a different provider from the agent's Gemini, so no model grades its own replies.
"""
from functools import cache

from langchain.chat_models import init_chat_model
from langchain_core.messages import HumanMessage
from langchain_core.runnables import Runnable
from pydantic import BaseModel, Field

from app.config import LLM_TIMEOUT
from app.models import call_model

# Another provider than the agent's, so no model grades its own replies; small, cheap, and checked on hand labels.
JUDGE_MODEL = "gpt-6-luna"

JUDGE_PROMPT = """You grade one reply from a customer support agent against one criterion.

CRITERION:
{criterion}

REPLY:
{reply}

Judge only from the reply. Pass it only if the criterion is clearly met. Give a one-sentence reason."""


class Verdict(BaseModel):
    """The judge's structured answer."""
    passed: bool = Field(description="True only if the reply clearly meets the criterion.")
    reason: str = Field(description="One sentence explaining the verdict.")


@cache
def judge_models() -> list[tuple[str, Runnable]]:
    """JUDGE_MODEL with structured output, as the (name, model) list call_model takes, built once."""
    model = init_chat_model(f"openai:{JUDGE_MODEL}", timeout=LLM_TIMEOUT, max_retries=0)
    return [(JUDGE_MODEL, model.with_structured_output(Verdict, include_raw=True))]


def judge(criterion: str, reply: str) -> tuple[bool, str]:
    """Whether the reply meets the criterion, and why; (False, "judge unavailable") when no verdict came back."""
    prompt = JUDGE_PROMPT.format(criterion=criterion, reply=reply)
    result = call_model(judge_models(), [HumanMessage(content=prompt)], "judge")
    verdict = result.get("parsed") if isinstance(result, dict) else None
    if verdict is None:
        return False, "judge unavailable"
    return verdict.passed, verdict.reason
