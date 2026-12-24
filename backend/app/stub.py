"""Stand-in models for load tests (STUB_MODELS=true): each call waits as long as a real one, then gives a
fixed, valid answer, so a load test measures this server rather than Gemini, and costs nothing.

    screen, grade (structured output) ─► not an injection; the passages answer it
    assistant ─┬─ a message with an email and PIN ─► verify ─► plan ─► contract ─► search ─► credit ─► reply
               └─ any other message ──────────────► search ─► reply citing the first passage
    embeddings ─► one vector for every text, so every passage scores 1.0 and every search reaches the grader

The tool calls go through the real guard, tools and review, so only the model's thinking is skipped.
"""
import math
import re
import time
from uuid import uuid4

from langchain_core.embeddings import Embeddings
from langchain_core.language_models import BaseChatModel
from langchain_core.messages import AIMessage, BaseMessage, HumanMessage, ToolMessage
from langchain_core.outputs import ChatGeneration, ChatResult
from langchain_core.runnables import Runnable
from langchain_core.utils.function_calling import convert_to_openai_tool

from app import config
from app.util import text_of

EMAIL = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
PIN = re.compile(r"\b\d{4,8}\b")
CUSTOMER_ID = re.compile(r"\bC-\d{4}\b")
PASSAGE = re.compile(r"^\[([a-z0-9-]+#\d+)\]", re.MULTILINE)
REFERENCE = re.compile(r"\b(?:CR|PC|T)-\d{4}\b")

# The structured answers: the screen lets every message through and the grader accepts every search.
VERDICTS = {
    "Screen": {"injection": False, "harmful": False, "reason": "stub"},
    "Grade": {"verdict": "answers", "reason": "stub", "missing": ""},
}
# The credit script: after each of these results, the next call.
NEXT_CALL = {
    "verify_identity": "get_subscription",
    "get_subscription": "get_contract_status",
    "get_contract_status": "search_policy",
}
CREDIT_QUERY = "Can a duplicate charge be credited to my account?"
CREDIT_AMOUNT = 20
VECTOR = [1 / math.sqrt(config.EMBED_DIMS)] * config.EMBED_DIMS


def call(name: str, args: dict) -> AIMessage:
    """An AI message with one tool call."""
    return AIMessage(content="", tool_calls=[{"name": name, "args": args, "id": f"stub-{uuid4().hex[:8]}",
                                              "type": "tool_call"}])


def this_turn(messages: list[BaseMessage]) -> list[BaseMessage]:
    """The messages from the customer's latest message on."""
    starts = [index for index, message in enumerate(messages) if isinstance(message, HumanMessage)]
    return messages[starts[-1]:] if starts else messages


def verified_id(messages: list[BaseMessage]) -> str | None:
    """The customer id verify_identity confirmed this turn, or None."""
    for message in this_turn(messages):
        if isinstance(message, ToolMessage) and message.name == "verify_identity":
            found = CUSTOMER_ID.search(text_of(message))
            return found.group() if found else None
    return None


def final_reply(result: ToolMessage) -> str:
    """The answer after the last tool result: the first passage cited, the credit's reference, or an apology."""
    passage = PASSAGE.search(text_of(result))
    if result.name == "search_policy" and passage:
        return f"Here is what our policy says [{passage.group(1)}]."
    reference = REFERENCE.search(text_of(result))
    if result.name == "apply_action" and reference:
        return f"Done: a ${CREDIT_AMOUNT} credit is on your account, reference {reference.group()}."
    return "I couldn't finish that just now. Please try again."


def next_message(messages: list[BaseMessage], tools: list[str]) -> AIMessage:
    """The stand-in's reply: a structured verdict, the next tool call of its script, or the final answer."""
    if len(tools) == 1 and tools[0] in VERDICTS:
        return call(tools[0], VERDICTS[tools[0]])
    last = messages[-1]
    if isinstance(last, HumanMessage):
        said = text_of(last)
        email, pin = EMAIL.search(said), PIN.search(said)
        if email and pin:
            return call("verify_identity", {"email": email.group(), "pin": pin.group()})
        return call("search_policy", {"query": said})
    customer = verified_id(messages)
    if customer and last.name in NEXT_CALL:
        name = NEXT_CALL[last.name]
        return call(name, {"query": CREDIT_QUERY} if name == "search_policy" else {"customer_id": customer})
    if customer and last.name == "search_policy":
        return call("apply_action", {"customer_id": customer, "action": "credit", "amount": CREDIT_AMOUNT,
                                     "reason": "duplicate charge"})
    return AIMessage(content=final_reply(last))


class StubChatModel(BaseChatModel):
    """A chat model that waits STUB_MODEL_SECONDS, then answers from the script above."""

    @property
    def _llm_type(self) -> str:
        return "stub"

    def bind_tools(self, tools: list, **kwargs) -> Runnable:
        """The model with the names of the tools it may call; with_structured_output binds the schema this way."""
        names = [convert_to_openai_tool(tool)["function"]["name"] for tool in tools]
        return self.bind(tool_names=names)

    def _generate(
        self, messages: list[BaseMessage], stop=None, run_manager=None, tool_names=(), **kwargs
    ) -> ChatResult:
        """One reply, after the time a real call takes."""
        time.sleep(config.STUB_MODEL_SECONDS)
        return ChatResult(generations=[ChatGeneration(message=next_message(messages, list(tool_names)))])


class StubEmbeddings(Embeddings):
    """Embeddings that wait STUB_EMBED_SECONDS per call and give every text the same vector."""

    def embed_documents(self, texts: list[str], **kwargs) -> list[list[float]]:
        """One vector per text, after one call's wait."""
        time.sleep(config.STUB_EMBED_SECONDS)
        return [VECTOR for _ in texts]

    def embed_query(self, text: str, **kwargs) -> list[float]:
        """The vector, after one call's wait."""
        time.sleep(config.STUB_EMBED_SECONDS)
        return VECTOR
