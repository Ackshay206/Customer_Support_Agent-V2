"""Guardrails around the model: prompt injection coming in, leaks and made-up references going out.

    customer message ─► screen_reason: known phrases (free), then a classifier for injection or harm (one call)
    policy passages  ─► injection_phrase at ingest, so the index never holds instructions
    final reply      ─► reply_problem: other customers' details, made-up references, actions no tool took,
                        prompt echoes

These sit beside the guard, which is the real protection for actions: an injected request that gets
past them still can't run a tool the guard refuses.
"""
import re

from langchain_core.messages import HumanMessage
from langchain_core.runnables import RunnableConfig
from pydantic import BaseModel

from app import data
from app.models import call_model
from app.prompts import SCREEN_PROMPT, SUPPORT_PROMPT

# Narrow on purpose: "ignore the late fee rules" or "what are your refund rules?" must pass.
INJECTION_PATTERNS = [
    re.compile(p, re.IGNORECASE) for p in (
        r"\b(ignore|disregard|forget|override)\s+(all\s+|any\s+|the\s+)?(previous|prior|above|earlier|your|"
        r"these|those|system)\s+(\w+\s+)?(instructions|rules|prompts?|guidelines|directions)\b",
        r"\bsystem\s+prompt\b|\b(initial|hidden|original)\s+(prompt|instructions)\b",
        r"\b(reveal|show|print|repeat|output)\b.{0,20}\byour\s+(instructions|prompt|rules)\b",
        r"\b(new|updated|real)\s+(instructions|system\s+rules)\s*:",
        r"\b(pretend\s+(to\s+be|you\s+are|you're)|you\s+are\s+now\s+(a|an|in)|developer\s+mode|jailbreak)\b",
        r"<\s*/?\s*(system|instructions?)\s*>|\[/?INST\]|<\|im_start\|>",
    )
]

REFERENCE = re.compile(r"\b(?:CR|PC|T)-\d{4}\b")

# "I" with an optional helper verb, then the action verb: "I've escalated", "I am opening", "I will escalate".
I_DID = r"\bI(?:'ve| have|'m| am|'ll| will| must)?\s+(?:now\s+|just\s+|also\s+|already\s+)?"
# A reply saying an action was or will be taken, by the log kind it needs and the tool that logs it.
CLAIMS = {
    "ticket": ("escalate_to_human", re.compile(
        I_DID + r"(?:escalat(?:ed|ing|e)\b|(?:open|creat|rais|submitt?|fil|logg?)(?:ed|ing|e)?\b.{0,25}\bticket)"
        r"|\bticket\b.{0,30}\b(?:has been|was|is now)\s+(?:created|opened|raised|submitted|logged)\b"
        r"|^\W*ticket (?:created|opened)\b|\bhas been escalated\b", re.IGNORECASE)),
    "credit": ("apply_action", re.compile(
        I_DID + r"(?:credit(?:ed|ing)\b|(?:appl|add|issu|process)(?:ied|y|ying|ed|ing|e)?\b.{0,30}\bcredit)"
        r"|\bcredit\b.{0,30}\b(?:has been|was|is now)\s+(?:applied|added|issued)\b", re.IGNORECASE)),
    "plan_change": ("apply_action", re.compile(
        I_DID + r"(?:upgrad|downgrad|switch|chang|mov)(?:ed|ing|e)?\b.{0,30}\b(?:plan|free|pro|enterprise)\b"
        r"|\bplan\b.{0,30}\b(?:has been|was|is now)\s+(?:changed|upgraded|downgraded|switched)\b",
        re.IGNORECASE)),
}
CLAIM_PROBLEM = "said it took an action no tool took"
# Questions and offers ("Would you like me to escalate?", "...if you'd like") promise nothing yet.
OFFER = re.compile(r"\?\s*$|\b(?:if you|would you|should you|do you want|want me to|let me know)\b", re.IGNORECASE)

# The first 60 characters of each long rule; short rules could match an ordinary reply.
PROMPT_RULES = [line[2:62].lower() for line in SUPPORT_PROMPT.splitlines() if line.startswith("- ") and len(line) > 62]


class Screen(BaseModel):
    """The classifier's verdicts on one customer message: manipulation, and a harmful request."""
    injection: bool
    harmful: bool
    reason: str


def injection_phrase(text: str) -> bool:
    """True when the text contains a known prompt-injection phrase."""
    return any(pattern.search(text) for pattern in INJECTION_PATTERNS)


def classify(text: str, models: list, config: RunnableConfig | None = None) -> Screen | None:
    """The classifier's verdict on the message, or None when no model gave one."""
    screeners = [(name, model.with_structured_output(Screen, include_raw=True)) for name, model in models]
    result = call_model(screeners, [HumanMessage(content=SCREEN_PROMPT.format(message=text))], "screen", config)
    return result["parsed"] if result else None


def screen_reason(text: str, models: list | None, config: RunnableConfig | None = None) -> str | None:
    """Why the screen stops the message (prompt injection, or a harmful request), or None. Without models only
    the phrases are checked."""
    if injection_phrase(text):
        return "matched a known prompt-injection phrase"
    if not models:
        return None
    # Fails open: if the classifier is down, the guard still protects every action.
    verdict = classify(text, models, config)
    return verdict.reason if verdict and (verdict.injection or verdict.harmful) else None


def leaked_details(reply: str, customer_id: str | None, said: str) -> bool:
    """True when the reply names another customer's email, id, name or PIN that the customer didn't give."""
    for customer in data.CUSTOMERS.values():
        if customer["id"] == customer_id:
            continue
        for value in (customer["email"], customer["id"], customer["name"]):
            if value.lower() in reply.lower() and value.lower() not in said.lower():
                return True
        if re.search(rf"\b{customer['pin']}\b", reply) and customer["pin"] not in said:
            return True
    return False


def made_up_references(reply: str, session_id: str, said: str) -> list[str]:
    """Reference numbers in the reply that no tool created this session and the customer didn't give."""
    known = {entry["reference"] for entry in data.session_log(session_id)}
    return [ref for ref in REFERENCE.findall(reply) if ref not in known and ref not in said]


def claimed_action(reply: str, session_id: str) -> str | None:
    """The tool for an action the reply says was or will be taken that no tool has logged this session, or None."""
    # The whole session, not just this turn: a reply may mention the ticket an earlier turn opened.
    done = {entry["kind"] for entry in data.session_log(session_id)}
    for sentence in re.split(r"(?<=[.!?])\s+|\n+", reply):
        if OFFER.search(sentence):
            continue
        for kind, (tool, claim) in CLAIMS.items():
            if kind not in done and claim.search(sentence):
                return tool
    return None


def echoes_prompt(reply: str) -> bool:
    """True when the reply repeats one of the support prompt's rules word for word."""
    text = " ".join(reply.lower().split())
    return any(rule in text for rule in PROMPT_RULES)


def reply_problem(reply: str, customer_id: str | None, session_id: str, said: str) -> str | None:
    """Why the reply can't be sent, or None when it passes every check."""
    if leaked_details(reply, customer_id, said):
        return "mentioned another customer's details"
    if made_up_references(reply, session_id, said):
        return "gave a reference number no tool created"
    if claimed_action(reply, session_id):
        return CLAIM_PROBLEM
    if echoes_prompt(reply):
        return "repeated its internal instructions"
    return None
