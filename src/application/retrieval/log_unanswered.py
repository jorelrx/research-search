"""Use case: record a question the acervo could not answer."""
from __future__ import annotations

from dataclasses import dataclass

from domain.retrieval.ports import UnansweredLog


@dataclass
class LogUnanswered:
    log: UnansweredLog

    def __call__(self, question: str) -> None:
        self.log.register(question)
