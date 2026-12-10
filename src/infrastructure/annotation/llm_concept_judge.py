"""`ConceptJudge` on top of the selectable chat model (`infrastructure.llm`).

Given pairs of concept labels whose vectors are close but not close enough to
merge on the score alone, says what each pair is: the same notion, one broader
than the other, related, or distinct. Nothing it says is written as text: a
verdict only merges two existing concepts or links them, so there is no quote
to check here; the use case drops any verdict about a pair it did not ask.
"""
from __future__ import annotations

import json
from typing import Callable

from domain.annotation.resolution import CONCEPT_VERDICTS, ConceptPair, ConceptVerdict
from infrastructure.llm.base import (
    ChatModel, LLMAuthError, LLMError, LLMUsageLimitError, Message,
    unavailable,
)
from shared.exceptions import AnnotatorUnavailable

# c1 (2026-11-24): first version. Its examples are invented, never taken from
# the acervo or the gold sets.
PROMPT_VERSION = "c1"

SYSTEM_PROMPT = """\
You resolve concepts in a library of public-domain books. Each concept has an
English label, a Brazilian Portuguese label and up to two quotes showing how a
book uses it. You receive pairs of concepts whose labels are close, and for
each pair you say what the first concept (a) is to the second (b):

- `same`: both labels name the same notion as the books use it, so they must
  become one concept: "Civic virtue" and "Virtue of the citizen"; "Lived time"
  and "Time as lived".
- `broader`: a is the more general notion and b a kind or part of it:
  "Virtue" and "Civic virtue".
- `narrower`: a is the kind or part, b the more general notion.
- `related`: the same area, but neither is the other nor contains it:
  "Courage" and "Temperance"; "Memory" and "Habit".
- `distinct`: they only look alike: "Law of nature" (a moral law) and
  "Natural law" (a regularity of physics), when the quotes show the two uses.

A qualifier that changes the notion is never `same`: "Free will" and "Will"
are `broader`/`narrower`, not `same`. When the quotes show two books using one
word for two different notions, answer `distinct`. When unsure between `same`
and anything else, do not answer `same`: a wrong merge is worse than two
concepts left apart.

Return only the JSON object required by the schema, with one verdict per pair
you were given, using the pair's `a` and `b` ids exactly.
"""

VERDICT_SCHEMA: dict = {
    "type": "object",
    "properties": {"verdicts": {"type": "array", "items": {
        "type": "object",
        "properties": {
            "a": {"type": "integer"},
            "b": {"type": "integer"},
            "verdict": {"type": "string", "enum": list(CONCEPT_VERDICTS)},
        },
    }}},
}


class LLMConceptJudge:
    prompt_version = PROMPT_VERSION

    def __init__(self, chat: ChatModel | None = None, *,
                 factory: Callable[[], ChatModel] | None = None,
                 provider: str = "", model: str = "") -> None:
        """Either a ready `chat`, or a `factory` resolved on the first call,
        so a bad LLM setting fails a resolution job, never the process."""
        self._chat = chat
        self._factory = factory
        self.provider = chat.provider if chat is not None else provider
        self.model = chat.model if chat is not None else model

    def _resolve(self) -> ChatModel:
        if self._chat is None:
            try:
                self._chat = self._factory()
            except LLMError as exc:
                raise AnnotatorUnavailable(str(exc)) from exc
            self.provider, self.model = self._chat.provider, self._chat.model
        return self._chat

    def judge(self, pairs: list[ConceptPair]) -> list[ConceptVerdict]:
        messages = [Message("system", SYSTEM_PROMPT), Message("user", _render(pairs))]
        try:
            completion = self._resolve().complete(
                messages, schema=VERDICT_SCHEMA)
        except (LLMUsageLimitError, LLMAuthError) as exc:
            raise unavailable(exc, "resolve concepts") from exc
        asked = {(p.a.id, p.b.id) for p in pairs}
        try:
            data = json.loads(completion.text)
            verdicts = [ConceptVerdict(int(v["a"]), int(v["b"]), str(v["verdict"]))
                        for v in data["verdicts"]]
        except (KeyError, TypeError, ValueError) as exc:
            raise ValueError(f"concept judge reply is malformed: {exc!r}") from exc
        return [v for v in verdicts
                if (v.a_id, v.b_id) in asked and v.verdict in CONCEPT_VERDICTS]


def _side(label) -> str:
    text = " — ".join(part for part in (label.label_en, label.label_pt) if part)
    quotes = "".join(f"\n    quote: {q}" for q in label.quotes)
    return f"{text} (books: {label.books}, fragments: {label.fragments}){quotes}"


def _render(pairs: list[ConceptPair]) -> str:
    return "\n".join(
        f"=== pair a={p.a.id} b={p.b.id}\n  a: {_side(p.a)}\n  b: {_side(p.b)}\n"
        for p in pairs)
