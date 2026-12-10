"""`QuestionInventor` on top of the selectable chat model (`infrastructure.llm`).

Invents the questions a curious reader would put to a public-domain library
and that the current catalogue probably cannot answer, so the growth loop can
probe for missing books before any reader asks. The questions are only
searched, never stored as knowledge.
"""
from __future__ import annotations

import json
from typing import Callable

from domain.growth.gaps import normalise_question
from infrastructure.llm.base import (
    ChatModel, LLMAuthError, LLMError, LLMUsageLimitError, Message,
    unavailable,
)
from shared.exceptions import AnnotatorUnavailable

# q1 (2026-11-28): first version. Its examples are invented, never taken from
# the acervo or the gold sets.
PROMPT_VERSION = "q1"

MAX_QUESTION_CHARS = 300

SYSTEM_PROMPT = """\
You help grow a library of public-domain books. You receive its catalogue, one
book per line, and a number. Invent that many questions a curious reader would
put to a public-domain library and that THIS catalogue probably does not
cover.

- Each question must be answerable by some public-domain book, even if not
  one we hold.
- Write them in Portuguese or English.
- None may be about a book already in the catalogue.
- One question per item, without numbering.

Example: for a catalogue of seafaring memoirs, a good question is "How did
nineteenth-century apothecaries prepare remedies for fever?", and a bad one is
a question about a voyage already listed.

Return only the JSON object required by the schema.
"""

QUESTIONS_SCHEMA: dict = {
    "type": "object",
    "properties": {"questions": {"type": "array", "items": {"type": "string"}}},
}


class LLMQuestionInventor:
    prompt_version = PROMPT_VERSION

    def __init__(self, chat: ChatModel | None = None, *,
                 factory: Callable[[], ChatModel] | None = None,
                 provider: str = "", model: str = "") -> None:
        """Either a ready `chat`, or a `factory` resolved on the first call,
        so a bad LLM setting fails the growth job, never the process."""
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

    def invent(self, catalogue: list[str], count: int) -> list[str]:
        user = "Catalogue:\n" + "\n".join(catalogue) + f"\n\nInvent {count} questions."
        try:
            completion = self._resolve().complete(
                [Message("system", SYSTEM_PROMPT), Message("user", user)],
                schema=QUESTIONS_SCHEMA)
        except (LLMUsageLimitError, LLMAuthError) as exc:
            raise unavailable(exc, "inventor") from exc
        try:
            raw = [str(q) for q in json.loads(completion.text)["questions"]]
        except (KeyError, TypeError, ValueError) as exc:
            raise ValueError(f"question inventor reply is malformed: {exc!r}") from exc
        seen: set[str] = set()
        cleaned: list[str] = []
        for question in raw:
            question = question.strip()
            key = normalise_question(question)
            if not question or len(question) > MAX_QUESTION_CHARS or key in seen:
                continue
            seen.add(key)
            cleaned.append(question)
        return cleaned[:count]
