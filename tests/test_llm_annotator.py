"""LLMAnnotator against a fake chat model — no network."""
from __future__ import annotations

import json

import pytest

from domain.annotation.drafts import SPEAKERS, STANCES, AnnotationInput
from infrastructure.annotation.llm_annotator import (
    ANNOTATION_SCHEMA, PROMPT_VERSION, LLMAnnotator,
)
from infrastructure.llm.base import (
    Completion, LLMAuthError, LLMError, LLMUsageLimitError,
)
from shared.exceptions import AnnotatorUnavailable


class FakeChat:
    provider, model = "fake", "fake-1"

    def __init__(self, text: str = "", error: Exception | None = None):
        self.text, self.error, self.calls = text, error, []

    def complete(self, messages, *, schema=None, timeout=None):
        self.calls.append((messages, schema))
        if self.error:
            raise self.error
        return Completion(self.text, self.model, self.provider)


def _inputs():
    return [
        AnnotationInput("1/2", "Alpha text here.", "Book > Ch1", "content",
                        "prose", "en", ("Seneca",)),
        AnnotationInput("1/3", "Beta passage there.", "Book > Ch2", "preface",
                        "prose", "en", ("Seneca",)),
    ]


def _find_enum(node, prop):
    if isinstance(node, dict):
        if prop in node.get("properties", {}):
            return node["properties"][prop].get("enum")
        for v in node.values():
            found = _find_enum(v, prop)
            if found:
                return found
    elif isinstance(node, list):
        for v in node:
            found = _find_enum(v, prop)
            if found:
                return found
    return None


def test_sends_schema_and_every_fragment():
    chat = FakeChat('{"fragments": []}')
    LLMAnnotator(chat).annotate(_inputs())
    (messages, schema), = chat.calls
    assert schema is ANNOTATION_SCHEMA
    assert [m.role for m in messages] == ["system", "user"]
    user = messages[1].content
    for item in _inputs():
        assert item.key in user and item.text in user
    assert tuple(_find_enum(ANNOTATION_SCHEMA, "stance")) == STANCES
    assert tuple(_find_enum(ANNOTATION_SCHEMA, "speaker")) == SPEAKERS
    annotator = LLMAnnotator(chat)
    assert (annotator.provider, annotator.model, annotator.prompt_version) == (
        "fake", "fake-1", PROMPT_VERSION)


def test_each_fragment_states_its_claim_limit():
    chat = FakeChat('{"fragments": []}')
    item = AnnotationInput("1/2", "Alpha text here.", "Book > Ch1", "content",
                           "prose", "en", ("Seneca",), max_claims=6)
    LLMAnnotator(chat).annotate([item])
    (messages, _), = chat.calls
    assert "max claims: 6" in messages[1].content


def test_parses_drafts():
    payload = {"fragments": [
        {"key": "1/2",
         "concepts": [{"label_en": "Time", "label_pt": "Tempo",
                       "aliases_pt": ["procrastinação"], "quote": "Alpha text here"},
                      {"label_en": "Rest", "label_pt": "Descanso",
                       "quote": "Alpha"}],
         "claims": [{"text_pt": "Afirma.", "stance": "asserts",
                     "speaker": "author", "speaker_name": "",
                     "quote": "Alpha text here", "concepts": ["Time"]},
                    {"text_pt": "Outra.", "stance": "reports",
                     "speaker": "quoted", "speaker_name": "Zeno",
                     "quote": "Alpha text"}]},
        {"key": "1/3"},
    ]}
    drafts = LLMAnnotator(FakeChat(json.dumps(payload))).annotate(_inputs())
    first, second = drafts
    assert first.key == "1/2"
    assert first.concepts[0].aliases_pt == ("procrastinação",)
    assert first.concepts[1].aliases_pt == ()
    assert first.claims[0].concepts == ("Time",)
    assert first.claims[1].concepts == ()
    assert first.claims[1].speaker_name == "Zeno"
    assert (second.concepts, second.claims) == ((), ())


def test_quota_and_auth_become_unavailable():
    for error in (LLMUsageLimitError("quota"), LLMAuthError("login")):
        with pytest.raises(AnnotatorUnavailable):
            LLMAnnotator(FakeChat(error=error)).annotate(_inputs())
    plain = LLMError("boom")
    with pytest.raises(LLMError) as info:
        LLMAnnotator(FakeChat(error=plain)).annotate(_inputs())
    assert info.value is plain
    assert not isinstance(info.value, AnnotatorUnavailable)


@pytest.mark.parametrize("text", ["not json", "[]", '{"other": 1}',
                                  '{"fragments": "x"}'])
def test_invalid_json_is_an_error(text):
    with pytest.raises(ValueError):
        LLMAnnotator(FakeChat(text)).annotate(_inputs())
