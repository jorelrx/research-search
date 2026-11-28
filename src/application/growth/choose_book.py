"""Shortlist the books that could answer a gap, and pick one.

The finder is the only network reach; the librarian is the only LLM call, and
it is skipped when there is nothing to choose between.
"""
from __future__ import annotations

import logging
from collections.abc import Callable, Iterable
from dataclasses import dataclass

from application.growth.budget import LlmBudget
from domain.growth.books import Candidate, by_author, rank_candidates
from domain.growth.ports import BookFinder, GrowthBooks, Librarian

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class Shortlist:
    candidates: list[Candidate]
    # Distinct rows matched before the exclusion (0 with an author: Gutendex
    # holds nothing of theirs, unless a term failed).
    matched: int
    # Terms whose search raised: an outage says nothing about what Gutendex
    # holds, so no caller may turn it into permanent state.
    failed_terms: int = 0


@dataclass(frozen=True)
class Choice:
    candidate: Candidate
    reason: str
    shortlist: tuple[Candidate, ...]


@dataclass
class ChooseBook:
    finder: BookFinder
    ingested: Callable[[], list[int]]
    books: GrowthBooks
    max_terms: int = 6
    max_candidates: int = 10

    def _excluded(self, exclude: set[int]) -> set[int]:
        """The caller's, the acervo's, the books whose ingest failed because of
        them, and the books an attempt is still bringing in (for any gap)."""
        return (set(exclude) | set(self.ingested()) | self.books.failed_books()
                | self.books.pending_books())

    def shortlist(self, terms: list[str], exclude: set[int],
                  author: str | None = None) -> Shortlist:
        """The ranked candidates, how many distinct rows matched before the
        exclusion, and how many terms failed to search."""
        found: dict[str, list[dict]] = {}
        failed = 0
        for term in terms[:self.max_terms]:
            try:
                rows = self.finder.find(term)
            except Exception as error:
                log.warning("book search for %r failed: %s", term, error)
                failed += 1
                continue
            found[term] = by_author(rows, author) if author else rows
        matched = {row["id"] for rows in found.values() for row in rows}
        ranked = rank_candidates(found, self._excluded(exclude), self.max_candidates)
        return Shortlist(ranked, len(matched), failed)

    def terms(self, librarian: Librarian, budget: LlmBudget,
              questions: list[str]) -> list[str]:
        budget.spend("librarian")
        return librarian.terms(questions)

    def pick(self, librarian: Librarian, budget: LlmBudget, questions: list[str],
             shortlist: list[Candidate]) -> Choice | None:
        if not shortlist:
            return None
        if len(shortlist) == 1:
            return Choice(shortlist[0], "only candidate", tuple(shortlist))
        budget.spend("librarian")
        book_id, reason = librarian.choose(questions, shortlist)
        chosen = next(c for c in shortlist if c.book_id == book_id)
        return Choice(chosen, reason, tuple(shortlist))

    def remaining(self, shortlist: Iterable[Candidate],
                  exclude: set[int]) -> list[Candidate]:
        gone = self._excluded(exclude)
        return [c for c in shortlist if c.book_id not in gone]
