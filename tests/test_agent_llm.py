"""Tool-call parsing, against a response LM Studio really produced.

Nothing here reaches the network: `LMStudio.chat` is exercised through an
injected fake client, and the parsing tests read the recorded fixture.
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from agent.llm import LLMUnreachable, LMStudio, ToolCall, parse_tool_calls

FIXTURE = Path(__file__).parent / "fixtures" / "lmstudio_tool_call.json"


def test_parses_the_recorded_lmstudio_response():
    message = json.loads(FIXTURE.read_text(encoding="utf-8"))

    calls = parse_tool_calls(message)

    assert calls == [ToolCall(id="m7EoE08mdSIR643g2HL46IbCHG9E2yeS",
                              name="search_acervo",
                              args={"q": "stoic acceptance of fate", "top": 10},
                              broken=False)]


def test_a_message_without_tool_calls_parses_to_nothing():
    assert parse_tool_calls({"role": "assistant", "content": "done"}) == []


def test_malformed_arguments_come_back_flagged_rather_than_raising():
    message = {"tool_calls": [{"id": "x", "type": "function", "function": {
        "name": "search", "arguments": "{\"q\": "}}]}

    call = parse_tool_calls(message)[0]

    assert call.broken is True
    assert call.args == {}
    assert call.name == "search"


def test_empty_arguments_parse_to_an_empty_dict_and_are_not_broken():
    message = {"tool_calls": [{"id": "x", "type": "function", "function": {
        "name": "list_books", "arguments": ""}}]}

    call = parse_tool_calls(message)[0]

    assert call.broken is False
    assert call.args == {}


def test_a_connection_failure_becomes_LLMUnreachable():
    """The daemon backs off on this and on nothing else, so the translation
    has to happen here rather than catching `Exception` in the loop."""
    import openai

    class FailingCompletions:
        def create(self, **kwargs):
            raise openai.APIConnectionError(request=None)

    class FailingClient:
        chat = type("C", (), {"completions": FailingCompletions()})()

    llm = LMStudio()
    llm.client = FailingClient()

    with pytest.raises(LLMUnreachable):
        llm.chat([{"role": "user", "content": "go"}], tools=[])


def test_chat_sends_the_model_and_tools_and_returns_a_plain_dict():
    captured = {}

    class FakeCompletions:
        def create(self, **kwargs):
            captured.update(kwargs)

            class Choice:
                message = type("M", (), {
                    "model_dump": staticmethod(
                        lambda: {"role": "assistant", "content": "hi"})})()

            return type("R", (), {"choices": [Choice()]})()

    class FakeClient:
        chat = type("C", (), {"completions": FakeCompletions()})()

    llm = LMStudio(model="qwen3.8-9b-distill")
    llm.client = FakeClient()

    message = llm.chat([{"role": "user", "content": "go"}], tools=[{"a": 1}])

    assert message == {"role": "assistant", "content": "hi"}
    assert captured["model"] == "qwen3.8-9b-distill"
    assert captured["tools"] == [{"a": 1}]
    assert captured["messages"][0]["content"] == "go"
