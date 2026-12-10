"""LLMLibrarian with a scripted chat model."""
from __future__ import annotations

import json

import pytest

from domain.growth.books import Candidate
from infrastructure.growth.llm_librarian import (
    MAX_TERMS, SYSTEM_PROMPT_CHOOSE, SYSTEM_PROMPT_TERMS, LLMLibrarian,
)
from infrastructure.llm.base import Completion, LLMError, LLMUsageLimitError
from shared.exceptions import AnnotatorUnavailable

C = [
    Candidate(11, "Alpha", ("Doe, Jane",), ("Tides",), ("en",), "A study of tides.", 50),
    Candidate(12, "Beta", ("Roe, Rick", "Poe, Pat"), ("Salt", "Sea"), ("fr",), "", 7),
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


def test_terms_are_cleaned_deduplicated_and_capped() -> None:
    chat = FakeChat(reply={"terms": [" The Book of Tides ", "the book of tides", "",
                                     "Doe", *"abcdefg"]})
    assert LLMLibrarian(chat).terms(["What moves the tides?"]) == [
        "The Book of Tides", "Doe", "a", "b", "c", "d"]
    assert MAX_TERMS == 6


def test_a_term_longer_than_eighty_characters_is_dropped() -> None:
    chat = FakeChat(reply={"terms": ["x" * 81, "y" * 80]})
    assert LLMLibrarian(chat).terms(["q"]) == ["y" * 80]


def test_an_empty_term_list_is_a_valid_answer() -> None:
    assert LLMLibrarian(FakeChat(reply={"terms": []})).terms(["q"]) == []


def test_the_terms_prompt_numbers_the_questions() -> None:
    chat = FakeChat(reply={"terms": []})
    LLMLibrarian(chat).terms(["First one?", "Second one?"])
    user = chat.messages[1].content
    assert "1. First one?" in user and "2. Second one?" in user
    assert "terms" in chat.schema["properties"]


def test_choose_returns_a_listed_book_and_one_line() -> None:
    chat = FakeChat(reply={"book_id": 12, "reason": "names the work\nmore"})
    assert LLMLibrarian(chat).choose(["q"], C) == (12, "names the work")


def test_choose_cuts_the_reason_at_300_characters() -> None:
    chat = FakeChat(reply={"book_id": 11, "reason": "r" * 500})
    assert LLMLibrarian(chat).choose(["q"], C) == (11, "r" * 300)


def test_choose_refuses_a_book_outside_the_candidates() -> None:
    with pytest.raises(ValueError):
        LLMLibrarian(FakeChat(reply={"book_id": 99, "reason": "x"})).choose(["q"], C)


def test_the_choose_prompt_carries_every_candidate() -> None:
    chat = FakeChat(reply={"book_id": 11, "reason": "x"})
    LLMLibrarian(chat).choose(["q"], C)
    user = chat.messages[1].content
    assert "=== book=11 title=Alpha authors=Doe, Jane languages=en downloads=50" in user
    assert "=== book=12 title=Beta authors=Roe, Rick; Poe, Pat languages=fr downloads=7" in user
    assert "subjects: Salt; Sea" in user and "summary: A study of tides." in user
    assert "1. q" in user


def test_a_malformed_reply_is_an_error() -> None:
    with pytest.raises(ValueError):
        LLMLibrarian(FakeChat(reply="not json")).terms(["q"])
    with pytest.raises(ValueError):
        LLMLibrarian(FakeChat(reply={"book": 1})).choose(["q"], C)


def test_quota_stops_the_librarian_as_unavailable() -> None:
    with pytest.raises(AnnotatorUnavailable):
        LLMLibrarian(FakeChat(error=LLMUsageLimitError("q"))).terms(["q"])
    with pytest.raises(AnnotatorUnavailable):
        LLMLibrarian(FakeChat(error=LLMUsageLimitError("q"))).choose(["q"], C)


def test_a_bad_provider_setting_is_unavailable() -> None:
    def factory():
        raise LLMError("unknown provider")
    librarian = LLMLibrarian(factory=factory, provider="p", model="m")
    with pytest.raises(AnnotatorUnavailable):
        librarian.terms(["q"])


def test_the_model_is_resolved_on_the_first_call() -> None:
    chat = FakeChat(provider="codex", model="big", reply={"terms": []})
    librarian = LLMLibrarian(factory=lambda: chat)
    assert librarian.prompt_version == "l1"
    librarian.terms(["q"])
    assert (librarian.provider, librarian.model) == ("codex", "big")


def test_the_prompts_name_a_named_work_first() -> None:
    assert "first" in SYSTEM_PROMPT_TERMS and "Project Gutenberg" in SYSTEM_PROMPT_TERMS
    assert "most downloaded" in SYSTEM_PROMPT_CHOOSE
