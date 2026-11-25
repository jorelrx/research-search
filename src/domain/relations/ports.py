"""What the outside world must provide for claims to be related."""
from __future__ import annotations

from typing import Protocol

from .drafts import PairInput, PairJudgement, RelationDraft, Side


class RelationJudge(Protocol):
    provider: str
    model: str
    prompt_version: str

    def judge(self, pairs: list[PairInput]) -> list[PairJudgement]: ...


class RelationStore(Protocol):
    def sides(self, book_id: int, path: str) -> Side | None:
        """The fragment and its claims in `RELATABLE_STANCES`; None when the
        fragment is gone."""
        ...

    def authors_overlap(self, a_book: int, b_book: int) -> bool: ...

    def done(self, prompt_version: str) -> dict[str, str]:
        """`pair_key` -> claims fingerprint of the pairs judged `ok`."""
        ...

    def start_run(self, book_id: int, provider: str, model: str,
                  prompt_version: str, total: int) -> int: ...

    def save_pair(self, run_id: int, pair: PairInput, fingerprint: str,
                  relations: list[RelationDraft]) -> None: ...

    def mark_failed(self, run_id: int, pair_key: str, fingerprint: str,
                    error: str) -> None: ...

    def update_run(self, run_id: int, counters: dict) -> None: ...

    def finish_run(self, run_id: int, status: str, counters: dict,
                   error: str | None = None) -> None: ...
