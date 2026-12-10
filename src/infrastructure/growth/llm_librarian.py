"""`Librarian` on top of the selectable chat model (`infrastructure.llm`).

Two jobs, both about finding a book the acervo lacks: turn the questions of a
gap into Gutendex search terms, and pick, among the candidates those terms
returned, the book most likely to answer them. Nothing it says is stored as
text: a term is only a search string and a choice must name a listed book.
"""
from __future__ import annotations

import json
from typing import Callable

from domain.growth.books import Candidate
from infrastructure.llm.base import (
    ChatModel, LLMAuthError, LLMError, LLMUsageLimitError, Message,
    unavailable,
)
from shared.exceptions import AnnotatorUnavailable

# l1 (2026-11-28): first version. Its examples are invented, never taken from
# the acervo or the gold sets.
PROMPT_VERSION = "l1"

MAX_TERMS = 6
MAX_TERM_CHARS = 80
MAX_REASON_CHARS = 300

SYSTEM_PROMPT_TERMS = """\
You are a librarian. A reader's questions could not be answered by our library
of public-domain books, and you must find the book that would answer them in
the catalogue of Project Gutenberg (public domain, almost everything
published before 1930).

Give search terms for that catalogue: an author's surname, a title, or a
subject, each from 1 to 5 words, in English and, when the likely book is in
another language, also in that language. When a question names a work, or an
author with a work, the title of that work is the first term. No quotation
marks and no search operators. Fewer, sharper terms beat many vague ones; an
empty list is a valid answer when nothing in the questions points at a book.

Example: for "What does Marlowe's The Salt Road say about the tide tables?"
(an invented work by an invented author), the terms are `The Salt Road`,
`Marlowe`, `tide tables`.

Return only the JSON object required by the schema.
"""

SYSTEM_PROMPT_CHOOSE = """\
You are a librarian. You receive a reader's questions and candidate books from
the Project Gutenberg catalogue, each with its title, authors, languages,
download count, subjects and summary. Choose the one book most likely to
contain passages that answer the questions.

- A work named in the questions wins over everything else.
- When the "questions" are quotations attributed to an author, choose the
  work they come from; if nothing allows you to tell, choose the
  most downloaded of that author's works.
- Prefer a book in the language of the questions, or in English.
- Choose only from the candidates, by `book_id`.

Justify the choice in one line.

Example: for the question "Where does the captain of the Tern lose his
charts?" and the candidates `The Tern's Last Voyage` (en, 900 downloads) and
`A Treatise on Charts` (en, 4000 downloads), choose the first: it is the work
the question is about, whatever the downloads.

Return only the JSON object required by the schema.
"""

TERMS_SCHEMA: dict = {
    "type": "object",
    "properties": {"terms": {"type": "array", "items": {"type": "string"}}},
}

CHOOSE_SCHEMA: dict = {
    "type": "object",
    "properties": {"book_id": {"type": "integer"}, "reason": {"type": "string"}},
}


class LLMLibrarian:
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

    def _ask(self, system: str, user: str, schema: dict) -> dict:
        try:
            completion = self._resolve().complete(
                [Message("system", system), Message("user", user)], schema=schema)
        except (LLMUsageLimitError, LLMAuthError) as exc:
            raise unavailable(exc, "librarian") from exc
        try:
            data = json.loads(completion.text)
        except ValueError as exc:
            raise ValueError(f"librarian reply is malformed: {exc!r}") from exc
        if not isinstance(data, dict):
            raise ValueError("librarian reply is malformed: not an object")
        return data

    def terms(self, questions: list[str]) -> list[str]:
        data = self._ask(SYSTEM_PROMPT_TERMS, _numbered(questions), TERMS_SCHEMA)
        try:
            raw = [str(t) for t in data["terms"]]
        except (KeyError, TypeError) as exc:
            raise ValueError(f"librarian reply is malformed: {exc!r}") from exc
        seen: set[str] = set()
        cleaned: list[str] = []
        for term in raw:
            term = term.strip()
            if not term or len(term) > MAX_TERM_CHARS or term.casefold() in seen:
                continue
            seen.add(term.casefold())
            cleaned.append(term)
        return cleaned[:MAX_TERMS]

    def choose(self, questions: list[str],
               candidates: list[Candidate]) -> tuple[int, str]:
        data = self._ask(SYSTEM_PROMPT_CHOOSE, _render_choice(questions, candidates),
                         CHOOSE_SCHEMA)
        try:
            book_id = int(data["book_id"])
            reason = str(data["reason"])
        except (KeyError, TypeError, ValueError) as exc:
            raise ValueError(f"librarian reply is malformed: {exc!r}") from exc
        if book_id not in {c.book_id for c in candidates}:
            raise ValueError(f"librarian chose a book that was not offered: {book_id}")
        lines = reason.strip().splitlines()
        return book_id, (lines[0] if lines else "")[:MAX_REASON_CHARS]


def _numbered(questions: list[str]) -> str:
    return "Questions:\n" + "\n".join(f"{i}. {q}" for i, q in enumerate(questions, 1))


def _render_choice(questions: list[str], candidates: list[Candidate]) -> str:
    blocks = "\n".join(
        f"=== book={c.book_id} title={c.title} authors={'; '.join(c.authors)} "
        f"languages={'; '.join(c.languages)} downloads={c.download_count}\n"
        f"subjects: {'; '.join(c.subjects)}\nsummary: {c.summary}\n"
        for c in candidates)
    return f"{_numbered(questions)}\n\nCandidates:\n{blocks}"
