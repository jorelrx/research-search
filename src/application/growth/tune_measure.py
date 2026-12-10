"""The measurement set of a tune run, one capture per question, and its replays.

The set (E-p) is the gold questions whose `anchor_books` are all ingested, in
the gold's own order; then the questions of the gaps being measured, a
`closed` gap's first; then the questions judged served, the
`MAX_SERVED_QUESTIONS` most recent. Questions without gold are kept once per
`question_norm`, the first that appears — so a closed gap's question wins over
an open gap's, and both over a served one.

Each strategy is queried once per question (`capture`); every configuration
then replays those rankings through the real `SearchAcervo` (`replay`), with a
single `CachingHydrator` so a passage's text is read once across all of them.

An outage never writes permanent state (T7): a strategy, query encoding or
hydration that fails raises `CaptureFailed` (so does replaying a strategy the
capture did not query), and the caller does not measure the run.
`JobCancelled` is not a failure and goes up as itself.
"""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field

from application.evaluation.matching import rank_of_hit
from application.evaluation.replay import (
    CachingHydrator, ReplayDefaults, capture, replay_search,
)
from domain.evaluation.ports import GoldSource
from domain.evaluation.tuning import TOP, MeasureQuestion
from domain.growth.gaps import GapQuestion, GapSummary, normalise_question
from domain.growth.ports import GapStore, SearchLog
from domain.growth.records import split_passage_key
from domain.retrieval.filters import Filters
from domain.retrieval.passage import Passage
from domain.retrieval.ports import PassageHydrator
from domain.retrieval.query import Query
from domain.retrieval.search_config import SearchParams
from domain.retrieval.strategy import RetrievalStrategy
from shared.contracts.progress import NullProgress, ProgressReporter
from shared.exceptions import JobCancelled

MAX_SERVED_QUESTIONS = 200
MEASURED_GAP_STATES = ("closed", "open", "diagnosed")
COVERED_GAP_STATES = ("open", "diagnosed")

Verdicts = dict[str, dict[tuple[int, str], str]]


class CaptureFailed(Exception):
    """The stores could not answer a capture or a replay: nothing is measured."""


@dataclass(frozen=True)
class Replayed:
    # The rank of the expected passage, gold questions only (None: not found).
    ranks: dict[str, int | None]
    # The first `TOP` passages of every question.
    top: dict[str, list[Passage]]


def _message(exc: Exception) -> str:
    """An exception's text, or its type when it carries none."""
    return str(exc) or type(exc).__name__


def _norm_of(record) -> str:
    return record.question_norm or normalise_question(record.question)


def lend_evidence(gaps: GapStore, log: SearchLog, gap_id: int,
                  members: list[GapQuestion], verdicts: Verdicts) -> None:
    """The passages the gap's diagnosis judged relevant count as `relevant`
    for the question of its last judged search; a `client` mark stays.
    Shared by the tune's measurement and the daily gap analysis."""
    evidence = gaps.evidence(gap_id)
    judged = evidence.get("questions") or []
    relevant = evidence.get("relevant") or []
    if not judged or not relevant:
        return
    last = judged[-1]
    record = next((m.record for m in members if m.record.id == last), None)
    if record is None:
        record = log.get(last)
    if record is None:
        return
    marks = verdicts.setdefault(_norm_of(record), {})
    for key in relevant:
        passage = split_passage_key(key)
        if marks.get(passage) != "client":
            marks[passage] = "relevant"


@dataclass
class TuneMeasure:
    gold: GoldSource
    book_ids: Callable[[], list[int]]
    gaps: GapStore
    log: SearchLog
    strategy_factory: Callable[[tuple[str, ...]], list[RetrievalStrategy]]
    prepare_query: Callable[[str], Query]
    hydrator: PassageHydrator
    defaults: ReplayDefaults
    progress: ProgressReporter = field(default_factory=NullProgress)

    def __post_init__(self) -> None:
        self._hydrator = CachingHydrator(self.hydrator)

    def questions(self) -> tuple[list[MeasureQuestion], Verdicts, list[int]]:
        """(the measurement set, verdicts per `norm`, the covered `open`/`diagnosed` gaps).

        A gap is covered when it has a question in the set, even one a closed
        gap's identical question stands for: the question is measured either way.
        """
        ingested = set(self.book_ids())
        out = [MeasureQuestion(q["id"], q["question"], "gold", expect=q["expect"],
                               anchor_books=tuple(q["anchor_books"]))
               for q in self.gold.questions()
               if all(b in ingested for b in q["anchor_books"])]
        seen: set[str] = set()

        def add(question: str, norm: str, kind: str, gap: GapSummary | None = None) -> None:
            if norm in seen:
                return
            seen.add(norm)
            out.append(MeasureQuestion(f"q:{norm}", question, kind, norm=norm,
                                       gap_id=gap.id if gap else None,
                                       gap_state=gap.state if gap else None))

        measured = sorted(self.gaps.measured(MEASURED_GAP_STATES),
                          key=lambda g: g.state != "closed")
        members: dict[int, list[GapQuestion]] = {}
        covered: list[int] = []
        for gap in measured:
            members[gap.id] = self.gaps.questions(gap.id)
            for member in members[gap.id]:
                add(member.record.question, _norm_of(member.record), "gap", gap)
            if members[gap.id] and gap.state in COVERED_GAP_STATES:
                covered.append(gap.id)
        for question, norm in self.log.served_questions(MAX_SERVED_QUESTIONS):
            add(question, norm, "served")

        norms = [q.norm for q in out if q.kind != "gold"]
        verdicts: Verdicts = self.log.passage_verdicts(norms) if norms else {}
        for gap in measured:
            if gap.diagnosis == "misranked":
                self._lend_evidence(gap.id, members[gap.id], verdicts)
        return out, verdicts, sorted(covered)

    def _lend_evidence(self, gap_id: int, members: list[GapQuestion],
                       verdicts: Verdicts) -> None:
        lend_evidence(self.gaps, self.log, gap_id, members, verdicts)

    def capture(self, questions: list[MeasureQuestion], names: tuple[str, ...]) -> dict:
        """Every named strategy's ranking for every question, queried once."""
        try:
            return capture([(q.id, q.question) for q in questions],
                           self.strategy_factory(names), self.prepare_query,
                           on_question=lambda i, n, _: self.progress.detail(
                               f"capturing {i}/{n}"))
        except JobCancelled:
            raise
        except Exception as exc:                                    # noqa: BLE001
            raise CaptureFailed(_message(exc)) from exc

    def replay(self, params: SearchParams, questions: list[MeasureQuestion],
               captured: dict) -> Replayed:
        """`params` replayed over the capture through the real search.

        A strategy the capture did not query is a `CaptureFailed`, never an
        empty ranking: replaying it as empty would measure a different search.
        """
        ranks: dict[str, int | None] = {}
        top: dict[str, list[Passage]] = {}
        for q in questions:
            rankings = captured.get(q.id)
            if rankings is None:
                raise CaptureFailed(f"question {q.id} was not captured")
            missing = [name for name in params.strategies if name not in rankings]
            if missing:
                raise CaptureFailed(
                    f"strategy {', '.join(missing)} was not captured for question {q.id}")
            search = replay_search(rankings, params.strategies, self.defaults,
                                   self._hydrator, weights=params.weight_map(),
                                   rrf_k=params.rrf_k,
                                   sparse_floor=params.sparse_min_top_score)
            try:
                passages, _, _ = search(q.question, Filters())
            except JobCancelled:
                raise
            except Exception as exc:                                # noqa: BLE001
                raise CaptureFailed(_message(exc)) from exc
            top[q.id] = passages[:TOP]
            if q.kind == "gold":
                ranks[q.id] = rank_of_hit(q.expect, passages, list(q.anchor_books))
        return Replayed(ranks=ranks, top=top)
