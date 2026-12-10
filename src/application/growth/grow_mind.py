"""Give every book in the acervo a mind: annotate, resolve, relate, project.

The `growth_mind` job, over `book_mind` (every book, not only the ones the
growth brought). Each book walks `pending -> annotated -> related ->
projected`, and the phase is written as soon as it is reached, so a quota stop
or a crash keeps what was done and the next run resumes from there (annotation
resumes by its own identity). Resolving concepts and projecting the graph are
global, so each runs once per run, not once per book.

The order of a run finishes what is near before starting anything new, so a
quota stop in the middle of a long annotation never leaves books parked in
`annotated` for good:

1. the books already `annotated` are resolved (once), related, and the books
   `related` then are projected (once);
2. the `pending` books are annotated, in the order `mind_pending()` gives
   (growth books first, then those with the fewest fragments left to
   annotate under the current prompt); the next run finishes them.

A book whose annotation left failed fragments stays `pending` (and one whose
relation left failed pairs stays `annotated`), with the count in `failed`. A
graph outage leaves the books `related`: the projection is derived and runs
again later. A book no longer in the acervo is skipped and listed in
`missing`. `AnnotatorUnavailable` and `JobCancelled` rise; any other error is
recorded.

The time box: `deadline()` (True once time is up) is read before each book
of the relate and annotate loops, never in the middle of one. Once it says
so, the run stops there — the books left keep their phase, nothing further is
projected or annotated — and the result carries `"time_box": True`; the job
still ends `completed`. All four stages open and close either way.

`annotated` names the books the relate step read (they came in annotated),
`related` the books the project step read, `projected` the books projected.
`moved` names, per phase, only the books this run moved into it — the books
the annotate step finished are in `moved["annotated"]`: what the growth diary
records.
"""
from __future__ import annotations

import logging
from collections.abc import Callable, Iterable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field

from domain.growth.ports import GrowthBooks
from shared.contracts.progress import NullProgress, ProgressReporter
from shared.exceptions import AnnotatorUnavailable, JobCancelled

log = logging.getLogger(__name__)

STAGES = ("1/4 resolve concepts", "2/4 relate", "3/4 project mind", "4/4 annotate")


def _never() -> bool:
    return False


@dataclass
class GrowMind:
    books: GrowthBooks
    annotate: Callable[[int], dict]
    resolve: Callable[[], dict]
    relate: Callable[[int], dict]
    project: Callable[[], dict]
    # The ids of the books in the acervo now.
    ingested: Callable[[], Iterable[int]]
    progress: ProgressReporter = field(default_factory=NullProgress)
    # Filled in as the phases are written, when the caller passes one: what
    # moved before a `JobCancelled` (which carries nothing) stays readable.
    moved: dict[str, list[int]] | None = None
    # True once the run's time is up; read between books only.
    deadline: Callable[[], bool] = _never

    def __call__(self) -> dict:
        """The result; `AnnotatorUnavailable` rises with `partial` set to the
        result so far (its `moved` names the phases already written)."""
        everything = self.books.mind_pending()
        in_acervo = set(self.ingested())
        pending = [(b, p) for b, p in everything if b in in_acervo]
        moved = self.moved if self.moved is not None else {}
        for phase in ("annotated", "related", "projected"):
            moved.setdefault(phase, [])
        result: dict = {"books": [b for b, _ in pending], "annotated": [], "related": [],
                        "projected": [], "failed": {},
                        "missing": [b for b, _ in everything if b not in in_acervo],
                        "moved": moved}
        try:
            self._walk(pending, result)
        except AnnotatorUnavailable as exc:
            exc.partial = result
            raise
        return result

    def _walk(self, pending: list[tuple[int, str]], result: dict) -> None:
        phases = dict(pending)
        self.progress.plan(list(STAGES))

        annotated = [b for b, p in pending if p == "annotated"]
        result["annotated"] = list(annotated)
        with self._stage(STAGES[0], 1 if annotated else 0):
            if annotated:
                self._once("resolve", self.resolve, result)
                self.progress.advance()

        with self._stage(STAGES[1], len(annotated)):
            for book_id in annotated:
                if self._time_is_up(result):
                    break
                if self._relate(book_id, result):
                    self._move(book_id, "related", result)
                    phases[book_id] = "related"
                self.progress.advance()

        related = [b for b, _ in pending if phases[b] == "related"]
        with self._stage(STAGES[2], 1 if related and not result.get("time_box") else 0):
            if related and not result.get("time_box"):
                result["related"] = list(related)
                if self._once("project", self.project, result):
                    for book_id in related:
                        self._move(book_id, "projected", result)
                    result["projected"] = list(related)
                self.progress.advance()

        to_annotate = [b for b, p in pending if p == "pending"]
        with self._stage(STAGES[3], 0 if result.get("time_box") else len(to_annotate)):
            if not result.get("time_box"):
                for book_id in to_annotate:
                    if self._time_is_up(result):
                        break
                    if self._annotate(book_id, result):
                        self._move(book_id, "annotated", result)
                    self.progress.advance()

    def _time_is_up(self, result: dict) -> bool:
        if self.deadline():
            result["time_box"] = True
            return True
        return False

    def _move(self, book_id: int, phase: str, result: dict) -> None:
        self.books.set_mind_phase(book_id, phase)
        result["moved"][phase].append(book_id)

    def _annotate(self, book_id: int, result: dict) -> bool:
        try:
            outcome = self.annotate(book_id)
        except (AnnotatorUnavailable, JobCancelled):
            raise
        except Exception as exc:                                   # noqa: BLE001
            log.warning("annotating book %s failed: %s", book_id, exc)
            result["failed"][book_id] = str(exc)
            return False
        return _clean(outcome, book_id, "fragments", result)

    def _relate(self, book_id: int, result: dict) -> bool:
        try:
            outcome = self.relate(book_id)
        except (AnnotatorUnavailable, JobCancelled):
            raise
        except Exception as exc:                                   # noqa: BLE001
            log.warning("relating book %s failed: %s", book_id, exc)
            result["failed"][book_id] = str(exc)
            return False
        return _clean(outcome, book_id, "pairs", result)

    @staticmethod
    def _once(key: str, step: Callable[[], dict], result: dict) -> bool:
        try:
            step()
        except (AnnotatorUnavailable, JobCancelled):
            raise
        except Exception as exc:                                   # noqa: BLE001
            log.warning("%s failed: %s", key, exc)
            result[key] = f"failed: {exc}"
            return False
        return True

    @contextmanager
    def _stage(self, label: str, total: int) -> Iterator[None]:
        self.progress.begin_stage(label, total)
        try:
            yield
        finally:
            self.progress.end_stage()


def _clean(outcome: dict, book_id: int, unit: str, result: dict) -> bool:
    """Whether a step left nothing failed; a partial one is recorded with its count."""
    failed = outcome.get("failed")
    if failed:
        result["failed"][book_id] = f"{failed} {unit} failed"
    return not failed
