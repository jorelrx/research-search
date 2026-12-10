"""Record one answered search so the growth loop can judge it later.

Logging must never cost a search: any failure becomes a log line and `None`.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass

from domain.growth.ports import SearchLog
from domain.growth.records import Hit, SearchRecord
from domain.retrieval.passage import Passage

logger = logging.getLogger(__name__)


@dataclass
class RecordSearch:
    log: SearchLog

    def __call__(self, question: str, params: dict, passages: list[Passage],
                 took_ms: int, status: int, origin: str = "api",
                 config_version: int | None = None) -> int | None:
        try:
            hits = [Hit(rank=rank, book_id=p.fragment.book_id, path=p.fragment.path,
                        score=p.score, book_title=p.book_title)
                    for rank, p in enumerate(passages, start=1)]
            return self.log.record(SearchRecord(
                question=question, params=params, hits=hits,
                took_ms=took_ms, status=status, origin=origin,
                config_version=config_version))
        except Exception as exc:                                  # noqa: BLE001
            logger.warning("search not recorded: %s", exc)
            return None
