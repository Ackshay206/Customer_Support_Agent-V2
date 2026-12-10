"""Tests for the LangSmith tracing helpers."""
import pytest

from app.tracing import mask, trace_callbacks


@pytest.mark.parametrize(("text", "path", "expected"), [
    ("Email ava@acme.test, PIN 1111", ["inputs", "input"], "Email <email>, PIN <pin>"),
    ("my pin is 4821", ["messages", 0, "content"], "my pin is <pin>"),
    ("{'email': 'ava@acme.test', 'pin': '1111'}", ["input"], "{'email': '<email>', 'pin': '<pin>'}"),
    ("1111", ["tool_calls", 0, "args", "pin"], "<pin>"),
    ("Applied a $20 credit, reference CR-1042.", ["output"], "Applied a $20 credit, reference CR-1042."),
])
def test_mask_hides_emails_and_pins_and_nothing_else(text, path, expected):
    assert mask(text, path) == expected


def test_no_tracer_is_added_when_tracing_is_off():
    assert trace_callbacks() == []
