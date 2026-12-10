"""LLMImprovementWriter with a scripted chat model."""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from domain.growth.improvements import KIND_FILES
from infrastructure.growth.llm_improvement_writer import (
    DRAFT_SCHEMA, SYSTEM_PROMPT, LLMImprovementWriter,
)
from infrastructure.llm.base import (
    Completion, LLMAuthError, LLMError, LLMUsageLimitError,
)
from shared.exceptions import AnnotatorUnavailable

REPLY = {"diagnosis": "As três perguntas ficaram sem passagem relevante.",
         "suggestion": "Inspecionar src/application/retrieval/search_acervo.py (fusão)."}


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


def test_a_draft_is_the_two_fields_stripped() -> None:
    chat = FakeChat(reply={k: f"  {v} " for k, v in REPLY.items()})
    assert LLMImprovementWriter(chat).draft(
        "retrieval", "T", {"a": 1}, KIND_FILES["retrieval"]) == (
        REPLY["diagnosis"], REPLY["suggestion"])


def test_the_evidence_and_the_files_reach_the_prompt() -> None:
    chat = FakeChat(reply=REPLY)
    LLMImprovementWriter(chat).draft(
        "retrieval", "Lacuna 4", {"gap": {"id": 4}}, KIND_FILES["retrieval"])
    user = chat.messages[1].content
    assert "Lacuna 4" in user and '"id": 4' in user
    assert "src/domain/retrieval/rrf.py" in user
    assert chat.schema == DRAFT_SCHEMA
    assert LLMImprovementWriter.prompt_version == "p1"


@pytest.mark.parametrize("reply", [
    "not json", {"diagnosis": "x"}, {"diagnosis": "", "suggestion": REPLY["suggestion"]},
    {"diagnosis": 3, "suggestion": REPLY["suggestion"]},
    {"diagnosis": "x", "suggestion": "Melhore a busca."},
    {"diagnosis": "x" * 3001, "suggestion": REPLY["suggestion"]}])
def test_a_malformed_reply_is_an_error(reply) -> None:
    with pytest.raises(ValueError):
        LLMImprovementWriter(FakeChat(reply=reply)).draft(
            "retrieval", "T", {}, KIND_FILES["retrieval"])


def test_quota_and_login_are_unavailable() -> None:
    for error in (LLMUsageLimitError("quota"), LLMAuthError("login")):
        with pytest.raises(AnnotatorUnavailable):
            LLMImprovementWriter(FakeChat(error=error)).draft("other", "T", {}, ())


def test_a_bad_provider_setting_is_unavailable() -> None:
    def broken():
        raise LLMError("unknown provider")
    with pytest.raises(AnnotatorUnavailable):
        LLMImprovementWriter(factory=broken).draft("other", "T", {}, ())


def test_the_prompt_example_names_no_text_of_the_gold() -> None:
    from test_evaluate_annotations import _shingles
    prompt = _shingles(SYSTEM_PROMPT)
    gold = Path(__file__).parent / "gold"
    shared = set()
    loaded = {"books": 0, "annotations": 0}
    for folder in loaded:
        for path in (gold / folder).glob("*.json"):
            data = json.loads(path.read_text(encoding="utf-8"))
            texts: list[str] = [q.get("question", "") for q in data.get("queries", [])]
            for fragment in data.get("fragments", []):
                texts += [c.get("anchor", "") for c in fragment.get("claims", [])]
            loaded[folder] += len([t for t in texts if t])
            for text in texts:
                shared |= prompt & _shingles(text)
    assert all(loaded.values()), loaded
    assert shared == set()
