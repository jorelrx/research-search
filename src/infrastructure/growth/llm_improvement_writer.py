"""`ImprovementWriter` on top of the selectable chat model (`infrastructure.llm`).

Drafts the diagnosis and the suggestion of an improvement proposal from the
evidence the growth loop recorded. The draft is text for a human to read:
nothing it says is stored as knowledge, and a suggestion that names no file of
the list is refused.
"""
from __future__ import annotations

import json
from typing import Callable

from domain.growth.improvements import MAX_DRAFT_CHARS, cites_a_file
from infrastructure.llm.base import (
    ChatModel, LLMAuthError, LLMError, LLMUsageLimitError, Message,
    unavailable,
)
from shared.exceptions import AnnotatorUnavailable

# p1 (2026-11-28): first version. Its example is invented, never taken from
# the acervo or the gold sets.
PROMPT_VERSION = "p1"

SYSTEM_PROMPT = """\
You write improvement proposals for the code of a semantic library of
public-domain books (Python; layers domain -> application -> infrastructure ->
presentation under src/). Its growth loop met a problem it could not fix
without changing code. You receive the problem's kind, a title, a list of
files where that kind of change usually lives, and the evidence the loop
recorded (JSON: questions, verdicts, attempts, measures).

Write, in Portuguese:
- "diagnosis": what the evidence shows, in at most six sentences. Use only
  the evidence: never invent a measure, a passage, a book or a question.
- "suggestion": what to change and where, in at most eight sentences, naming
  at least one file of the list by its full path.

Example (invented): kind "parsing", evidence {"book_id": 99999, "coverage":
61.5, "min_coverage": 90.0}. A good suggestion names
src/infrastructure/parsing/strategies.py and says which step of the strategy
cascade to inspect for a book whose chapters sit inside tables; a bad one
says "improve the parser".

Return only the JSON object required by the schema.
"""

DRAFT_SCHEMA: dict = {
    "type": "object",
    "properties": {"diagnosis": {"type": "string"}, "suggestion": {"type": "string"}},
}


class LLMImprovementWriter:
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

    def draft(self, kind: str, title: str, evidence: dict,
              files: tuple[str, ...]) -> tuple[str, str]:
        user = (f"Kind: {kind}\nTitle: {title}\nFiles:\n" + "\n".join(files)
                + "\n\nEvidence:\n"
                + json.dumps(evidence, ensure_ascii=False, indent=2, sort_keys=True))
        try:
            completion = self._resolve().complete(
                [Message("system", SYSTEM_PROMPT), Message("user", user)],
                schema=DRAFT_SCHEMA)
        except (LLMUsageLimitError, LLMAuthError) as exc:
            raise unavailable(exc, "writer") from exc
        try:
            reply = json.loads(completion.text)
            diagnosis, suggestion = reply["diagnosis"], reply["suggestion"]
            if not isinstance(diagnosis, str) or not isinstance(suggestion, str):
                raise TypeError("diagnosis and suggestion must be strings")
            diagnosis, suggestion = diagnosis.strip(), suggestion.strip()
            if not diagnosis or not suggestion:
                raise ValueError("empty field")
            if len(diagnosis) > MAX_DRAFT_CHARS or len(suggestion) > MAX_DRAFT_CHARS:
                raise ValueError(f"longer than {MAX_DRAFT_CHARS} characters")
            if not cites_a_file(suggestion):
                raise ValueError("the suggestion names no listed file")
        except (KeyError, TypeError, ValueError) as exc:
            raise ValueError(f"improvement writer reply is malformed: {exc!r}") from exc
        return diagnosis, suggestion
