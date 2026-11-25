"""`RelationJudge` on top of the selectable chat model (`infrastructure.llm`).

Given pairs of echoing fragments from books with no author in common, each
with the claims annotated on it, says which claim of one side agrees with,
opposes, refines or answers a claim of the other. Every relation carries one
literal quote per side; the use case checks them against the fragment texts,
and checks that the two claims are of the pair, one on each side, sharing a
concept. This adapter only drops answers about pairs it was not asked.
"""
from __future__ import annotations

import json
from typing import Callable

from domain.relations.drafts import (
    RELATIONS, ClaimRef, PairInput, PairJudgement, RelationDraft, Side,
)
from infrastructure.llm.base import (
    ChatModel, LLMAuthError, LLMError, LLMUsageLimitError, Message,
)
from shared.exceptions import AnnotatorUnavailable

# r1 (2026-11-25): first version. Its examples are invented, never taken from
# the acervo, the audit sample or the gold sets.
PROMPT_VERSION = "r1"

SYSTEM_PROMPT = """\
You relate positions taken in two passages from different authors of a
library of public-domain books. Each pair gives the two passages in full,
where they sit in their books, their authors, and the claims already found in
each passage, numbered by id, with stance, speaker and concepts.

For each pair, relate a claim of side A to a claim of side B when, and only
when, the two passages take positions on the same question. Use at most 3
relations per pair, and only between claims that share a concept. The
relations:

- `agrees`: both hold the same position, even in other words: "Habit is
  learned by repetition" and "What is done often becomes easy to do".
- `opposes`: one holds what the other denies: "Fear of punishment is what
  keeps a city just" and "No city stays just through fear alone".
- `refines`: claim_a qualifies, narrows or extends claim_b, without denying
  it: "Courage needs knowledge of what is to be feared" refines "Courage is
  standing firm in danger".
- `answers`: claim_a replies to the problem or objection that claim_b
  raises: "We remember because each image leaves a trace" answers "How can
  the mind hold what is no longer present?".

`agrees` and `opposes` read both ways. For `refines` and `answers`, claim_a
is the claim that refines or answers, so choose the order. Two passages that
merely discuss the same topic, without positions that meet, have no relation:
answer the pair with an empty list. That is an answer, not a failure.

For every relation, `quote_a` is the sentence of claim_a's passage where the
relation shows, and `quote_b` the one of claim_b's passage, each copied
literally, word for word, from its own passage (at least 3 words). `note_pt`
is one sentence in Brazilian Portuguese saying why the two claims relate.

Return only the JSON object required by the schema, with one entry per pair
you were given, using the pair's key and the claim ids exactly.
"""

RELATION_SCHEMA: dict = {
    "type": "object",
    "properties": {"pairs": {"type": "array", "items": {
        "type": "object",
        "properties": {
            "key": {"type": "string"},
            "relations": {"type": "array", "items": {
                "type": "object",
                "properties": {
                    "claim_a": {"type": "integer"},
                    "claim_b": {"type": "integer"},
                    "relation": {"type": "string", "enum": list(RELATIONS)},
                    "quote_a": {"type": "string"},
                    "quote_b": {"type": "string"},
                    "note_pt": {"type": "string"},
                },
            }},
        },
    }}},
}


class LLMRelationJudge:
    prompt_version = PROMPT_VERSION

    def __init__(self, chat: ChatModel | None = None, *,
                 factory: Callable[[], ChatModel] | None = None,
                 provider: str = "", model: str = "") -> None:
        """Either a ready `chat`, or a `factory` resolved on the first call,
        so a bad LLM setting fails a relate job, never the process."""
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

    def judge(self, pairs: list[PairInput]) -> list[PairJudgement]:
        messages = [Message("system", SYSTEM_PROMPT), Message("user", render(pairs))]
        try:
            completion = self._resolve().complete(messages, schema=RELATION_SCHEMA)
        except (LLMUsageLimitError, LLMAuthError) as exc:
            raise AnnotatorUnavailable(str(exc)) from exc
        asked = {p.key for p in pairs}
        try:
            data = json.loads(completion.text)
            judgements = [
                PairJudgement(str(entry["key"]), tuple(
                    RelationDraft(
                        pair_key=str(entry["key"]),
                        claim_a=int(r["claim_a"]), claim_b=int(r["claim_b"]),
                        relation=str(r["relation"]),
                        quote_a=str(r["quote_a"]), quote_b=str(r["quote_b"]),
                        note_pt=str(r.get("note_pt") or ""))
                    for r in entry.get("relations") or ()))
                for entry in data["pairs"]]
        except (KeyError, TypeError, ValueError, AttributeError) as exc:
            raise ValueError(f"relation judge reply is malformed: {exc!r}") from exc
        return [j for j in judgements if j.pair_key in asked]


def _claim(claim: ClaimRef) -> str:
    speaker = claim.speaker + (f" ({claim.speaker_name})" if claim.speaker_name else "")
    concepts = ", ".join(label for _, label in claim.concept_labels)
    return (f"    [{claim.id}] {claim.stance}, {speaker}: {claim.text_pt}"
            f"\n        concepts: {concepts}")


def _side(name: str, side: Side) -> str:
    authors = "; ".join(side.authors) or "unknown"
    claims = "\n".join(_claim(c) for c in side.claims)
    return (f"--- side {name}: book {side.book_id}, {authors}\n"
            f"    where: {side.breadcrumb}\n"
            f"    passage:\n{side.text}\n"
            f"    claims:\n{claims}")


def render(pairs: list[PairInput]) -> str:
    return "\n\n".join(
        f"=== pair {p.key} (shared concepts: {', '.join(p.shared_concepts)})\n"
        f"{_side('A', p.a)}\n{_side('B', p.b)}"
        for p in pairs)
