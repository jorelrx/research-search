"""Give the books the growth added a mind: annotate, resolve, relate, project.

The `growth_mind` job. Each book walks `pending -> annotated -> related ->
projected`, and the phase is written as soon as it is reached, so a quota stop
or a crash keeps what was done and the next run resumes from there (annotation
resumes by its own identity). Resolving concepts and projecting the graph are
global, so each runs once per batch, not once per book.

A book whose annotation left failed fragments stays `pending` (and one whose
relation left failed pairs stays `annotated`), with the count in `failed`. A
graph outage leaves the books `related`: the projection is derived and runs
again later. A growth book no longer in the acervo (removed by hand) is
skipped and listed in `missing`. `AnnotatorUnavailable` and `JobCancelled`
rise; any other error is recorded.

`annotated` and `related` name the books in that phase after its step (the
ones the next step reads), which includes books that came in already there;
`moved` names, per phase, only the books this run moved into it: what the
growth diary records.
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

STAGES = ("1/4 annotate", "2/4 resolve concepts", "3/4 relate", "4/4 project mind")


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

        with self._stage(STAGES[0], sum(1 for p in phases.values() if p == "pending")):
            for book_id, phase in pending:
                if phase != "pending":
                    continue
                if self._annotate(book_id, result):
                    self._move(book_id, "annotated", result)
                    phases[book_id] = "annotated"
                self.progress.advance()

        annotated = [b for b, _ in pending if phases[b] == "annotated"]
        result["annotated"] = list(annotated)
        with self._stage(STAGES[1], 1 if annotated else 0):
            if annotated:
                self._once("resolve", self.resolve, result)
                self.progress.advance()

        with self._stage(STAGES[2], len(annotated)):
            for book_id in annotated:
                if self._relate(book_id, result):
                    self._move(book_id, "related", result)
                    phases[book_id] = "related"
                self.progress.advance()

        related = [b for b, _ in pending if phases[b] == "related"]
        result["related"] = list(related)
        with self._stage(STAGES[3], 1 if related else 0):
            if related and self._once("project", self.project, result):
                for book_id in related:
                    self._move(book_id, "projected", result)
                result["projected"] = list(related)
            if related:
                self.progress.advance()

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
