"""LLMRelevanceJudge with a scripted chat model."""
from __future__ import annotations

import json

import pytest

from domain.growth.records import PassageToJudge
from infrastructure.growth.llm_relevance_judge import LLMRelevanceJudge
from infrastructure.llm.base import Completion, LLMError, LLMUsageLimitError
from shared.exceptions import AnnotatorUnavailable

PASSAGES = [
    PassageToJudge(1, "a", "Book A", "The first passage speaks of tides."),
    PassageToJudge(2, "b", "Book B", "The second passage speaks of salt."),
]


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


def test_a_verdict_and_its_passages_come_back() -> None:
    chat = FakeChat(reply={"verdict": "partial", "passages": [
        {"path": "1:a", "verdict": "partial"},
        {"path": "2:b", "verdict": "irrelevant"},
    ]})
    judge = LLMRelevanceJudge(chat)
    assert judge.judge("What moves the tides?", PASSAGES) == (
        "partial", {"1:a": "partial", "2:b": "irrelevant"})
    assert (judge.prompt_version, judge.provider, judge.model) == ("j1", "fake", "m")


def test_unknown_paths_and_verdicts_are_dropped() -> None:
    chat = FakeChat(reply={"verdict": "served", "passages": [
        {"path": "1:a", "verdict": "relevant"},
        {"path": "zz", "verdict": "relevant"},
        {"path": "a", "verdict": "relevant"},
        {"path": "2:a", "verdict": "relevant"},
        {"path": "2:b", "verdict": "great"},
    ]})
    assert LLMRelevanceJudge(chat).judge("q", PASSAGES) == ("served", {"1:a": "relevant"})


def test_a_bad_search_verdict_is_an_error() -> None:
    chat = FakeChat(reply={"verdict": "fine", "passages": []})
    with pytest.raises(ValueError):
        LLMRelevanceJudge(chat).judge("q", PASSAGES)


def test_a_reply_that_is_not_json_is_an_error() -> None:
    with pytest.raises(ValueError):
        LLMRelevanceJudge(FakeChat(reply="not json")).judge("q", PASSAGES)


def test_quota_and_login_failures_stop_as_unavailable() -> None:
    judge = LLMRelevanceJudge(FakeChat(error=LLMUsageLimitError("429")))
    with pytest.raises(AnnotatorUnavailable):
        judge.judge("q", PASSAGES)


def test_a_factory_failure_is_unavailable() -> None:
    def factory():
        raise LLMError("unknown provider")
    judge = LLMRelevanceJudge(factory=factory, provider="x", model="y")
    assert (judge.provider, judge.model) == ("x", "y")
    with pytest.raises(AnnotatorUnavailable):
        judge.judge("q", PASSAGES)


def test_the_factory_is_resolved_on_first_call() -> None:
    chat = FakeChat(provider="lm-studio", model="local",
                    reply={"verdict": "unserved", "passages": []})
    judge = LLMRelevanceJudge(factory=lambda: chat)
    assert judge.judge("q", PASSAGES) == ("unserved", {})
    assert (judge.provider, judge.model) == ("lm-studio", "local")


def test_the_prompt_carries_question_and_every_passage() -> None:
    chat = FakeChat(reply={"verdict": "unserved", "passages": []})
    LLMRelevanceJudge(chat).judge("What moves the tides?", PASSAGES)
    system, user = chat.messages[0].content, chat.messages[-1].content
    assert "served" in system and "relevant" in system
    assert "What moves the tides?" in user
    for p in PASSAGES:
        assert f"=== passage={p.book_id}:{p.path} book={p.book_title}\n{p.text}" in user
    assert chat.schema["properties"]["verdict"]["enum"] == ["served", "partial", "unserved"]


def test_one_path_in_two_books_gets_two_verdicts() -> None:
    twins = [PassageToJudge(11, "2.1.p3", "Book A", "On tides."),
             PassageToJudge(2680, "2.1.p3", "Book B", "On salt.")]
    chat = FakeChat(reply={"verdict": "served", "passages": [
        {"path": "11:2.1.p3", "verdict": "relevant"},
        {"path": "2680:2.1.p3", "verdict": "irrelevant"},
    ]})
    assert LLMRelevanceJudge(chat).judge("q", twins) == (
        "served", {"11:2.1.p3": "relevant", "2680:2.1.p3": "irrelevant"})
    user = chat.messages[-1].content
    assert "=== passage=11:2.1.p3 book=Book A" in user
    assert "=== passage=2680:2.1.p3 book=Book B" in user
