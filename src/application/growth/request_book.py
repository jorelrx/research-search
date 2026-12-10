"""A user's request for a book: searched, recorded, and turned into a gap that
is already known to be missing (no diagnosis needed: the user said so).

A broken baseline search (the 503 rule) is recorded as the 503 it was: it says
the acervo was unwell, not that it lacked the book. The gap is created anyway:
the user's word is the diagnosis."""
from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import dataclass

from application.growth.record_search import RecordSearch
from application.growth.search_and_judge import resolved_search, search_is_broken
from domain.growth.ports import GapStore, QuestionEncoder
from domain.retrieval.filters import Filters

ORIGIN = "request"


@dataclass
class RequestBook:
    """`search` has the `SearchAcervo` signature and its `strategies` field."""

    search: Callable
    record: RecordSearch
    gaps: GapStore
    encoder: QuestionEncoder

    def __call__(self, description: str) -> int:
        search = resolved_search(self.search)
        started = time.perf_counter()
        passages, _candidates, warnings = search(description, Filters(), top=None)
        took_ms = int((time.perf_counter() - started) * 1000)
        status = 503 if search_is_broken(passages, warnings, search.strategies) else 200
        search_id = self.record(description, {"top": None}, passages, took_ms, status,
                                origin=ORIGIN,
                                config_version=getattr(search, "config_version", None))
        if search_id is None:
            raise RuntimeError("request not recorded")
        return self.gaps.create(search_id, description, self.encoder.dense(description),
                                origin="user", state="diagnosed", diagnosis="missing")
