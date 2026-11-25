"""LLMConceptJudge with a scripted chat model."""
from __future__ import annotations

import json

import pytest

from domain.annotation.resolution import ConceptLabel, ConceptPair, ConceptVerdict
from infrastructure.annotation.llm_concept_judge import LLMConceptJudge
from infrastructure.llm.base import Completion, LLMUsageLimitError
from shared.exceptions import AnnotatorUnavailable


def _pair(a: int, b: int) -> ConceptPair:
    def label(i):
        return ConceptLabel(id=i, key=f"k{i}", label_en=f"Label {i}",
                            label_pt=f"rótulo {i}", books=1, fragments=2,
                            quotes=(f"a quote for {i}",))
    return ConceptPair(label(a), label(b), 0.85)


class Chat:
    provider, model = "p", "m"

    def __init__(self, reply=None, error=None):
        self.reply, self.error = reply, error
        self.messages = None

    def complete(self, messages, schema=None):
        self.messages = messages
        if self.error:
            raise self.error
        return Completion(text=json.dumps(self.reply), model="m", provider="p")


def test_reply_with_unknown_ids_is_dropped() -> None:
    chat = Chat({"verdicts": [
        {"a": 1, "b": 2, "verdict": "same"},
        {"a": 1, "b": 9, "verdict": "same"},
        {"a": 3, "b": 4, "verdict": "maybe"},
    ]})
    verdicts = LLMConceptJudge(chat).judge([_pair(1, 2), _pair(3, 4)])
    assert verdicts == [ConceptVerdict(1, 2, "same")]


def test_pairs_are_rendered_with_labels_and_quotes() -> None:
    chat = Chat({"verdicts": []})
    LLMConceptJudge(chat).judge([_pair(1, 2)])
    user = chat.messages[-1].content
    assert "a=1 b=2" in user and "Label 1 — rótulo 1" in user
    assert "a quote for 2" in user


def test_quota_becomes_annotator_unavailable() -> None:
    judge = LLMConceptJudge(Chat(error=LLMUsageLimitError("429")))
    with pytest.raises(AnnotatorUnavailable):
        judge.judge([_pair(1, 2)])


def test_prompt_version() -> None:
    assert LLMConceptJudge(Chat()).prompt_version == "c1"
