"""`Annotator` on top of the selectable chat model (`infrastructure.llm`).

Turns a batch of fragments into drafts: concepts and typed claims, each with a
quote. This adapter does not check the quotes; the use case does, against the
fragment text, and drops what does not match.
"""
from __future__ import annotations

import json
from typing import Callable

from domain.annotation.drafts import (
    SPEAKERS, STANCES, AnnotationInput, ClaimDraft, ConceptDraft, FragmentDraft,
)
from infrastructure.llm.base import (
    ChatModel, LLMAuthError, LLMError, LLMUsageLimitError, Message,
    unavailable,
)
from shared.exceptions import AnnotatorUnavailable

# a1 -> a2 (2026-11-21): a1 measured anchor 99.9%, stance 80% and speaker 75%
# on 20 gold pairs, below the 85% gate. a2 spells out who holds a position
# (a third party's view is `quoted`, an introduction is `editor`, an editor
# or translator relaying the book is `reports`) and what a `reductio` is,
# matching the gold conventions. Its examples are invented, never taken from
# the gold set it is measured on. Bumping it re-annotates all.
# a2 -> a3 (2026-11-21): a2 passed the gate (stance 88%, speaker 95%) but
# paired only 48% of the gold claims and saturated its flat cap of 4 (3.87 a
# fragment). a3 gives each fragment its own `max claims` (3 + one per hundred
# words, at most 8), keeps `text_pt` to what its quote says (the gate now
# rejects a paraphrase that far outgrows its quote), keeps a refused view and
# its verdict in separate quotes, and lets the text overrule a misleading
# section title, which a2 read as the editor's on the preface of a work.
PROMPT_VERSION = "a3"

SYSTEM_PROMPT = """\
You annotate fragments of public-domain books for a semantic library.
For each fragment you receive, return its key, its concepts and its claims.

Rules:
- At most 5 concepts per fragment, and at most the `max claims` given with
  the fragment. Cover the passage's distinct claims, one claim each, rather
  than restating one; give fewer when the passage has fewer. A fragment with
  no argumentative content gets empty lists.
- Every `quote` is copied LITERALLY from the fragment, in its original
  language, 3 to 40 words. Never translate, paraphrase or fix spelling.
- `label_en` is the philosophical term in English.
- `label_pt` and `aliases_pt` are in Brazilian Portuguese. Aliases include the
  modern vocabulary a reader today would use (e.g. "procrastinação",
  "culpa por descansar").
- `text_pt` restates in one Portuguese sentence what the claim's `quote`
  says, and nothing more: no cause, consequence, example or context taken
  from elsewhere in the passage, and no attribution (`speaker_name` holds
  it). When the claim needs more of the passage, quote more of it (up to 40
  words) instead of adding it to `text_pt`.
- A claim's `concepts` lists the `label_en` of the concepts it involves.
- Return only the JSON object required by the schema, with one entry per
  fragment key you were given and no other keys.

`speaker` is who HOLDS the position, not who writes the sentence:
- `author`: the book's author, in their own voice.
- `character`: a speaker the book stages in a dialogue, a play or a story,
  not the author speaking in their own voice.
- `editor`: the writer of an editorial section (an introduction, a
  commentary, an editor's note), even when that person also translated the
  book.
- `translator`: a section titled or signed as the translator's (a
  TRANSLATOR'S PREFACE, a translator's note). An introduction written by the
  translator is `editor`; a "Translated by ..." credit in the breadcrumb
  does not make a section the translator's.
- `quoted`: a third party, neither the writer of the section nor the book's
  author nor its characters: another thinker cited or paraphrased ("as Avicenna
  would have it...", "the followers of Mencius taught that..."), an anonymous opponent the
  writer stages ("it will be replied that...", "one might object...", a
  reasoning put in quotation marks for someone), or a common opinion the
  writer sets out to refuse. Put the holder's name in `speaker_name` when the
  text names one; otherwise leave it empty.
In an editorial section or the translator's preface, the writer relaying the
book's author or its characters is `editor` / `translator` with stance
`reports`, never `quoted`; that writer's own judgements are `asserts`.
The section's title and signature in the text decide whose section it is,
unless the text itself says otherwise: a section titled as an introduction
whose writer speaks as the book's author (or under the pen name the author
signs the work with), putting forward the work's own theses in the first
person, is the author's.
`breadcrumb` helps; `role` and `voice` can be wrong in either direction: an
author's own preface stored as an introduction, an editorial note stored as
`content`. In the author's own sections, never use `editor` or `translator`.

`stance` is what the passage does with the claim:
- `asserts`: the speaker puts it forward as true.
- `rejects`: the passage itself refuses it. A third party's view that the
  author argues against in this passage is `quoted` + `rejects`; a view
  refused only elsewhere in the book is `reports` here.
- `reports`: relayed without a verdict in this passage: a third party's view
  (`quoted`), or the book's author or characters as an editor or translator
  presents them (`editor` / `translator` + `reports`).
- `hypothesis`: put forward to be examined, not affirmed.
- `example`: an illustration of a point.
- `reductio`: a step of a reduction to absurdity: the speaker assumes a view
  only to derive from it an absurd or contradictory consequence, and refuses
  the view because of it. The derived consequence is `reductio`, never
  `asserts`.
When one sentence carries both the author's verdict and another's view, make
two claims: the other's view (`quoted`) and the author's verdict (`author`),
each with a quote of its own part only. A quote never spans the refused view
and the verdict on it.
"""

_STR = {"type": "string"}
ANNOTATION_SCHEMA: dict = {
    "type": "object",
    "properties": {"fragments": {"type": "array", "items": {
        "type": "object",
        "properties": {
            "key": _STR,
            "concepts": {"type": "array", "items": {
                "type": "object",
                "properties": {
                    "label_en": _STR, "label_pt": _STR,
                    "aliases_pt": {"type": "array", "items": _STR},
                    "quote": _STR,
                },
            }},
            "claims": {"type": "array", "items": {
                "type": "object",
                "properties": {
                    "text_pt": _STR,
                    "stance": {"type": "string", "enum": list(STANCES)},
                    "speaker": {"type": "string", "enum": list(SPEAKERS)},
                    "speaker_name": _STR,
                    "quote": _STR,
                    "concepts": {"type": "array", "items": _STR},
                },
            }},
        },
    }}},
}


class LLMAnnotator:
    prompt_version = PROMPT_VERSION

    def __init__(self, chat: ChatModel | None = None, *,
                 factory: Callable[[], ChatModel] | None = None,
                 provider: str = "", model: str = "") -> None:
        """Either a ready `chat`, or a `factory` resolved on the first
        `annotate` (with `provider`/`model` reported meanwhile): a bad LLM
        configuration then fails an annotation, never the process."""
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

    def annotate(self, inputs: list[AnnotationInput]) -> list[FragmentDraft]:
        messages = [Message("system", SYSTEM_PROMPT),
                    Message("user", _render(inputs))]
        try:
            completion = self._resolve().complete(messages, schema=ANNOTATION_SCHEMA)
        except (LLMUsageLimitError, LLMAuthError) as exc:
            raise unavailable(exc, "annotate") from exc
        try:
            return _parse(completion.text)
        except (KeyError, TypeError, AttributeError) as exc:
            raise ValueError(f"annotator reply is malformed: {exc!r}") from exc


def _render(inputs: list[AnnotationInput]) -> str:
    blocks = []
    for item in inputs:
        blocks.append(
            f"=== fragment key={item.key}\n"
            f"authors: {', '.join(item.authors)}\n"
            f"breadcrumb: {item.breadcrumb}\n"
            f"role: {item.role}\nvoice: {item.voice}\nlanguage: {item.language}\n"
            f"max claims: {item.max_claims}\n"
            f"text:\n{item.text}\n"
        )
    return "\n".join(blocks)


def _parse(text: str) -> list[FragmentDraft]:
    data = json.loads(text)
    if not isinstance(data, dict) or not isinstance(data.get("fragments"), list):
        raise ValueError("annotator reply has no `fragments` list")
    return [FragmentDraft(
        key=str(f["key"]),
        concepts=tuple(ConceptDraft(
            label_en=c["label_en"], label_pt=c["label_pt"],
            aliases_pt=tuple(c.get("aliases_pt") or ()), quote=c["quote"],
        ) for c in f.get("concepts") or ()),
        claims=tuple(ClaimDraft(
            text_pt=c["text_pt"], stance=c["stance"], speaker=c["speaker"],
            speaker_name=c.get("speaker_name") or "", quote=c["quote"],
            concepts=tuple(c.get("concepts") or ()),
        ) for c in f.get("claims") or ()),
    ) for f in data["fragments"]]
