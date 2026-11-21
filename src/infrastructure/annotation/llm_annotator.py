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
)
from shared.exceptions import AnnotatorUnavailable

PROMPT_VERSION = "a1"

SYSTEM_PROMPT = """\
You annotate fragments of public-domain books for a semantic library.
For each fragment you receive, return its key, its concepts and its claims.

Rules:
- At most 5 concepts and 4 claims per fragment. A fragment with no
  argumentative content gets empty lists.
- Every `quote` is copied LITERALLY from the fragment, in its original
  language, 3 to 40 words. Never translate, paraphrase or fix spelling.
- `label_en` is the philosophical term in English.
- `label_pt` and `aliases_pt` are in Brazilian Portuguese. Aliases include the
  modern vocabulary a reader today would use (e.g. "procrastinação",
  "culpa por descansar").
- `text_pt` is the claim paraphrased in one Portuguese sentence. Add no cause
  or conclusion that the passage does not have.
- `stance` is what the passage does with the claim: `asserts`, `rejects` (a
  position the passage refuses), `reports` (another's position, reported),
  `hypothesis`, `example`, or `reductio` (a step of a reduction to absurdity).
- `speaker` is who actually asserts it: `author`, `translator`, `character`,
  `editor` (comment by the editor or the introduction), or `quoted` (a cited
  author; put the name in `speaker_name`, otherwise leave it empty).
- A claim's `concepts` lists the `label_en` of the concepts it involves.
- Return only the JSON object required by the schema, with one entry per
  fragment key you were given and no other keys.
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
            raise AnnotatorUnavailable(str(exc)) from exc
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
