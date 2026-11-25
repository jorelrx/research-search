"""LLMRelationJudge with a scripted chat model."""
from __future__ import annotations

import json

import pytest

from domain.relations.drafts import ClaimRef, PairInput, PairJudgement, RelationDraft, Side
from infrastructure.llm.base import Completion, LLMAuthError, LLMUsageLimitError
from infrastructure.relations.llm_relation_judge import LLMRelationJudge
from shared.exceptions import AnnotatorUnavailable

KEY = "11:1.p1|2680:2.p3"


def _pair() -> PairInput:
    def side(book, path, claim_id):
        claim = ClaimRef(id=claim_id, book_id=book, path=path,
                         text_pt=f"afirmação {claim_id}", stance="asserts",
                         speaker="quoted", speaker_name="Someone", quote="q",
                         concept_ids=frozenset({7}), concept_labels=((7, "Free will"),))
        return Side(book_id=book, path=path, text=f"passage of {book}",
                    breadcrumb=f"Book {book} > Ch. 1", authors=(f"Author {book}",),
                    claims=(claim,))
    return PairInput(KEY, side(11, "1.p1", 1), side(2680, "2.p3", 2), 0.71,
                     ("Free will",))


class Chat:
    provider, model = "p", "m"

    def __init__(self, reply=None, error=None, raw=None):
        self.reply, self.error, self.raw = reply, error, raw
        self.messages = None

    def complete(self, messages, schema=None):
        self.messages = messages
        if self.error:
            raise self.error
        text = self.raw if self.raw is not None else json.dumps(self.reply)
        return Completion(text=text, model="m", provider="p")


def test_reply_is_parsed_and_unknown_pairs_dropped() -> None:
    chat = Chat({"pairs": [
        {"key": KEY, "relations": [{"claim_a": 2, "claim_b": 1, "relation": "answers",
                                    "quote_a": "x y z", "quote_b": "a b c",
                                    "note_pt": "Uma frase."}]},
        {"key": "9:1|10:1", "relations": []},
    ]})
    out = LLMRelationJudge(chat).judge([_pair()])
    assert out == [PairJudgement(KEY, (RelationDraft(KEY, 2, 1, "answers", "x y z",
                                                     "a b c", "Uma frase."),))]


def test_pair_answered_with_no_relation_is_kept() -> None:
    out = LLMRelationJudge(Chat({"pairs": [{"key": KEY, "relations": []}]})).judge([_pair()])
    assert out == [PairJudgement(KEY, ())]


def test_pairs_are_rendered_with_texts_and_numbered_claims() -> None:
    chat = Chat({"pairs": []})
    LLMRelationJudge(chat).judge([_pair()])
    user = chat.messages[-1].content
    assert f"=== pair {KEY}" in user and "passage of 2680" in user
    assert "[2] asserts, quoted (Someone): afirmação 2" in user
    assert "concepts: Free will" in user and "Book 11 > Ch. 1" in user


@pytest.mark.parametrize("error", [LLMUsageLimitError("quota"), LLMAuthError("auth")])
def test_quota_and_auth_become_unavailable(error) -> None:
    with pytest.raises(AnnotatorUnavailable):
        LLMRelationJudge(Chat(error=error)).judge([_pair()])


def test_malformed_reply_raises_value_error() -> None:
    with pytest.raises(ValueError):
        LLMRelationJudge(Chat(raw='{"pairs": [{"relations": []}]}')).judge([_pair()])
