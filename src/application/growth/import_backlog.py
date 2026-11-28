"""Re-run the old unanswered questions through the search as `backlog` searches.

Idempotent by construction: a question already logged with origin `backlog`
is skipped, so a second import records nothing and never touches the search.
"""
from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import dataclass, field

from application.growth.record_search import RecordSearch
from domain.growth.backlog import bad_answer_queries, dedupe, unanswered_questions
from domain.growth.gaps import normalise_question
from domain.growth.ports import SearchLog
from domain.retrieval.filters import Filters
from shared.contracts.progress import NullProgress, ProgressReporter

ORIGIN = "backlog"


@dataclass
class ImportBacklog:
    search: Callable
    record: RecordSearch
    log: SearchLog
    progress: ProgressReporter = field(default_factory=NullProgress)

    def __call__(self, unanswered_lines: list[str], bad_answer_lines: list[str]) -> dict:
        questions = dedupe(unanswered_questions(unanswered_lines)
                           + bad_answer_queries(bad_answer_lines))
        self.progress.set_total(len(questions))
        imported = skipped = 0
        for question in questions:
            self.progress.detail(question)
            if self.log.has_question(normalise_question(question), ORIGIN):
                skipped += 1
            else:
                started = time.perf_counter()
                passages, _candidates, warnings = self.search(question, Filters(), top=None)
                took_ms = int((time.perf_counter() - started) * 1000)
                broken = (not passages and warnings
                          and len(warnings) >= len(self.search.strategies))
                self.record(question, {"top": None}, passages, took_ms,
                            503 if broken else 200, origin=ORIGIN)
                imported += 1
            self.progress.advance()
        return {"imported": imported, "skipped": skipped}
