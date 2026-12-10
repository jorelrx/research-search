"""Re-run the old unanswered questions through the search as `backlog` searches.

A one-time import (spec 6.3): once the version's log holds any `backlog`
search, `already_imported` says so and the cycle stops reading the files.
Within a run it is idempotent too: a question already answered with origin
`backlog` is skipped without touching the search.
"""
from __future__ import annotations

import logging
import time
from collections.abc import Callable
from dataclasses import dataclass, field

from application.growth.record_search import RecordSearch
from application.growth.search_and_judge import resolved_search, search_is_broken
from domain.growth.backlog import bad_answer_queries, dedupe, unanswered_questions
from domain.growth.gaps import normalise_question
from domain.growth.ports import SearchLog
from domain.retrieval.filters import Filters
from shared.contracts.progress import NullProgress, ProgressReporter
from shared.exceptions import JobCancelled

log = logging.getLogger(__name__)

ORIGIN = "backlog"


@dataclass
class ImportBacklog:
    search: Callable
    record: RecordSearch
    log: SearchLog
    progress: ProgressReporter = field(default_factory=NullProgress)

    def already_imported(self) -> bool:
        return self.log.has_backlog()

    def __call__(self, unanswered_lines: list[str], bad_answer_lines: list[str]) -> dict:
        questions = dedupe(unanswered_questions(unanswered_lines)
                           + bad_answer_queries(bad_answer_lines))
        self.progress.set_total(len(questions))
        imported = skipped = failed = 0
        for question in questions:
            self.progress.detail(question)
            if self.log.has_question(normalise_question(question), ORIGIN):
                skipped += 1
            else:
                try:
                    self._import_one(question)
                except JobCancelled:
                    raise
                except Exception as exc:                          # noqa: BLE001
                    log.warning("backlog question not imported (%s): %s", exc, question)
                    failed += 1
                else:
                    imported += 1
            self.progress.advance()
        return {"imported": imported, "skipped": skipped, "failed": failed}

    def _import_one(self, question: str) -> None:
        search = resolved_search(self.search)
        started = time.perf_counter()
        passages, _candidates, warnings = search(question, Filters(), top=None)
        took_ms = int((time.perf_counter() - started) * 1000)
        broken = search_is_broken(passages, warnings, search.strategies)
        self.record(question, {"top": None}, passages, took_ms,
                    503 if broken else 200, origin=ORIGIN,
                    config_version=getattr(search, "config_version", None))
