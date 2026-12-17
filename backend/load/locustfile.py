"""Simulated customers for the load test: see load/baseline.sh, and the README's Load test section.

    PolicyCustomer (6 in 10): one policy question per conversation
    CreditCustomer (3 in 10): an email, a PIN and a double charge to credit, in one message
    Interrupter    (1 in 10): a question, then a new one as soon as the agent starts working

Every conversation gets a new session id and its own IP in IP_HEADER, so the per-visitor rate limits treat
the simulated customers as separate visitors. Each turn records "POST /chat" (time to the response headers,
which grows when requests queue for a thread), "<kind>: first token" and "<kind>: reply" (the whole turn).
"""
import json
import random
import time
import uuid

from locust import HttpUser, between, task

# The header compose.yaml tells the API to read the visitor's IP from (CLIENT_IP_HEADER).
IP_HEADER = "x-load-client-ip"
QUESTIONS = [
    "How do refunds work?",
    "Can I pay for Pro yearly?",
    "What happens to my data if I cancel?",
    "Who can see our invoices?",
    "How long does support take to reply?",
]
# A demo customer from app/data.py with an active Pro contract, so the credit goes through.
CREDIT_MESSAGE = "I was charged twice this month. My email is ava@acme.test and my PIN is 1111. Please credit it."
FOLLOW_UP = "Actually, how do I cancel instead?"


def visitor() -> dict:
    """A new conversation: its session id and the visitor's made-up IP."""
    octets = (random.randint(0, 255), random.randint(0, 255), random.randint(1, 254))
    return {"session_id": uuid.uuid4().hex, "ip": "10.{}.{}.{}".format(*octets)}


def ms_since(started: float) -> float:
    """Milliseconds since started (a perf_counter reading)."""
    return (time.perf_counter() - started) * 1000


class Customer(HttpUser):
    """One simulated customer; the subclasses say what they ask."""

    abstract = True
    # Reading the reply and typing the next conversation's first message.
    wait_time = between(3, 8)

    def record(self, name: str, ms: float, error: str | None = None) -> None:
        """Report one timing (or failure) to Locust under name."""
        self.environment.events.request.fire(request_type="SSE", name=name, response_time=ms, response_length=0,
                                             exception=RuntimeError(error) if error else None, context={})

    def turn(self, kind: str, chat: dict, text: str, until: str = "done") -> bool:
        """True when the message's events reached `until`: "done", or "step" to hang up once the agent starts."""
        started, first_token = time.perf_counter(), None
        body = {"session_id": chat["session_id"], "text": text, "mode": "chat"}
        with self.client.post("/chat", json=body, headers={IP_HEADER: chat["ip"]}, stream=True,
                              catch_response=True, name="POST /chat") as response:
            if response.status_code != 200:
                response.failure(f"HTTP {response.status_code}")
                self.record(f"{kind}: reply", ms_since(started), f"HTTP {response.status_code}")
                return False
            for line in response.iter_lines():
                if not line.startswith(b"data: "):
                    continue
                event = json.loads(line[6:])
                if event["type"] == "error":
                    response.failure(event["kind"])
                    self.record(f"{kind}: reply", ms_since(started), event["kind"])
                    return False
                if event["type"] == "token" and first_token is None:
                    first_token = ms_since(started)
                    self.record(f"{kind}: first token", first_token)
                if event["type"] == "done":
                    self.record(f"{kind}: reply", ms_since(started))
                    return True
                if event["type"] == until:
                    response.close()
                    return True
        self.record(f"{kind}: reply", ms_since(started), "stream ended early")
        return False


class PolicyCustomer(Customer):
    weight = 6

    @task
    def ask(self) -> None:
        self.turn("policy", visitor(), random.choice(QUESTIONS))


class CreditCustomer(Customer):
    weight = 3

    @task
    def credit(self) -> None:
        self.turn("credit", visitor(), CREDIT_MESSAGE)


class Interrupter(Customer):
    weight = 1

    @task
    def interrupt(self) -> None:
        chat = visitor()
        if self.turn("interrupted", chat, random.choice(QUESTIONS), until="step"):
            self.turn("interrupt", chat, FOLLOW_UP)
