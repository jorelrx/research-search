"""Vocabulary and records of the growth loop."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

FEEDBACK_VERDICTS = ("useless", "partial", "useful")
SEARCH_VERDICTS = ("served", "partial", "unserved")
PASSAGE_VERDICTS = ("relevant", "partial", "irrelevant")
SEARCH_ORIGINS = ("api", "backlog", "invented", "request", "rerun", "tune", "analysis")
# The only origins that feed the judge's sample and the grouping: real questions.
TRAFFIC_ORIGINS = ("api", "backlog")
GAP_STATES = ("open", "diagnosed", "closed", "stuck")
LLM_ROLES = ("judge", "librarian", "inventor", "writer")
GAP_ORIGINS = ("demand", "invented", "user")
GAP_DIAGNOSES = ("missing", "misranked")
BOOK_ORIGINS = ("demand", "citation", "invented", "user")
ATTEMPT_STATES = ("pending", "completed", "failed", "no_candidate", "error")
MIND_PHASES = ("pending", "annotated", "related", "projected")


def book_origin_of(gap_origin: str) -> str:
    """The origin a book brought in to close a gap carries."""
    return {"demand": "demand", "invented": "invented", "user": "user"}[gap_origin]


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
    config_version: int | None = None


def passage_key(book_id: int, path: str) -> str:
    """A passage's identity, the same as `Fragment.key`: a `path` alone repeats
    across books."""
    return f"{book_id}:{path}"


def split_passage_key(key: str) -> tuple[int, str]:
    """The inverse of `passage_key`. A book id never holds a colon; a path may."""
    book_id, _, path = key.partition(":")
    return int(book_id), path


@dataclass(frozen=True)
class Feedback:
    search_id: int
    verdict: str
    reason: str = ""
    # (book_id, path) of each passage the client points at.
    passages: tuple[tuple[int, str], ...] = ()


@dataclass(frozen=True)
class PassageToJudge:
    book_id: int
    path: str
    book_title: str
    text: str

    @property
    def key(self) -> str:
        return passage_key(self.book_id, self.path)


@dataclass(frozen=True)
class Judgement:
    search_id: int
    verdict: str
    # Keyed by `passage_key(book_id, path)`.
    passages: dict[str, str]
    prompt_version: str
    provider: str
    model: str
