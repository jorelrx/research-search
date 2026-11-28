"""A user's request for a book: searched, recorded, and turned into a gap that
is already known to be missing (no diagnosis needed: the user said so)."""
from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import dataclass

from application.growth.record_search import RecordSearch
from domain.growth.ports import GapStore, QuestionEncoder
from domain.retrieval.filters import Filters

ORIGIN = "request"


@dataclass
class RequestBook:
    search: Callable
    record: RecordSearch
    gaps: GapStore
    encoder: QuestionEncoder

    def __call__(self, description: str) -> int:
        started = time.perf_counter()
        passages, _candidates, _warnings = self.search(description, Filters(), top=None)
        took_ms = int((time.perf_counter() - started) * 1000)
        search_id = self.record(description, {"top": None}, passages, took_ms, 200,
                                origin=ORIGIN)
        if search_id is None:
            raise RuntimeError("request not recorded")
        return self.gaps.create(search_id, description, self.encoder.dense(description),
                                origin="user", state="diagnosed", diagnosis="missing")
