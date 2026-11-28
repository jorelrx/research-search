"""LLMQuestionInventor with a scripted chat model."""
from __future__ import annotations

import json

import pytest

from infrastructure.growth.llm_question_inventor import LLMQuestionInventor
from infrastructure.llm.base import Completion, LLMAuthError, LLMError
from shared.exceptions import AnnotatorUnavailable


class FakeChat:
    def __init__(self, provider="fake", model="m", reply=None, error=None):
        self.provider, self.model = provider, model
        self.reply, self.error = reply, error
        self.messages = None
        self.schema = None

    def complete(self, messages, *, schema=None, timeout=None):
        self.messages, self.schema = messages, schema
        if self.error:
            raise self.error
        text = self.reply if isinstance(self.reply, str) else json.dumps(self.reply)
        return Completion(text=text, model=self.model, provider=self.provider)


def test_invented_questions_are_deduplicated_and_capped() -> None:
    chat = FakeChat(reply={"questions": ["Why do tides turn?", "why do tides turn", "",
                                         "What is thrift?", "x?"]})
    assert LLMQuestionInventor(chat).invent(["Alpha — Doe, Jane — Tides"], 2) == [
        "Why do tides turn?", "What is thrift?"]


def test_a_question_longer_than_300_characters_is_dropped() -> None:
    chat = FakeChat(reply={"questions": ["q" * 301, "Short one?"]})
    assert LLMQuestionInventor(chat).invent(["Alpha"], 5) == ["Short one?"]


def test_the_catalogue_reaches_the_prompt() -> None:
    chat = FakeChat(reply={"questions": []})
    inventor = LLMQuestionInventor(chat)
    inventor.invent(["Alpha — Doe, Jane — Tides", "Beta — Roe, Rick — Salt"], 7)
    user = chat.messages[1].content
    assert "Alpha — Doe, Jane — Tides\nBeta — Roe, Rick — Salt" in user
    assert "7" in user
    assert inventor.prompt_version == "q1"


def test_a_malformed_reply_is_an_error() -> None:
    with pytest.raises(ValueError):
        LLMQuestionInventor(FakeChat(reply="not json")).invent(["Alpha"], 3)
    with pytest.raises(ValueError):
        LLMQuestionInventor(FakeChat(reply={"terms": []})).invent(["Alpha"], 3)


def test_a_bad_provider_setting_is_unavailable() -> None:
    def factory():
        raise LLMError("unknown provider")
    with pytest.raises(AnnotatorUnavailable):
        LLMQuestionInventor(factory=factory).invent(["Alpha"], 3)


def test_a_login_failure_is_unavailable() -> None:
    with pytest.raises(AnnotatorUnavailable):
        LLMQuestionInventor(FakeChat(error=LLMAuthError("401"))).invent(["Alpha"], 3)
