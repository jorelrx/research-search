"""Vocabulary and records of the growth loop."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

FEEDBACK_VERDICTS = ("useless", "partial", "useful")
SEARCH_VERDICTS = ("served", "partial", "unserved")
PASSAGE_VERDICTS = ("relevant", "partial", "irrelevant")
SEARCH_ORIGINS = ("api", "backlog")
GAP_STATES = ("open", "diagnosed", "closed", "stuck")
LLM_ROLES = ("judge",)


@dataclass(frozen=True)
class Hit:
    rank: int
    book_id: int
    path: str
    score: float
    book_title: str = ""


@dataclass
class SearchRecord:
    question: str
    params: dict
    hits: list[Hit]
    took_ms: int
    status: int
    origin: str = "api"
    id: int | None = None
    question_norm: str = ""
    ts: datetime | None = None


@dataclass(frozen=True)
class Feedback:
    search_id: int
    verdict: str
    reason: str = ""
    paths: tuple[str, ...] = ()


@dataclass(frozen=True)
class PassageToJudge:
    path: str
    book_title: str
    text: str


@dataclass(frozen=True)
class Judgement:
    search_id: int
    verdict: str
    passages: dict[str, str]
    prompt_version: str
    provider: str
    model: str
