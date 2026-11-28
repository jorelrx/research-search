"""`TuneMeasure`: the measurement set, one capture per question, replays.

The set is the gold questions whose books are all ingested, then the gaps'
questions (a closed gap first), then the questions judged served, one per
normalised question (E-p). The capture queries each strategy once; every
configuration replays it through the real `SearchAcervo`. A capture or
hydration that fails is a `CaptureFailed`: the run is not measured (T7).
"""
from __future__ import annotations

from datetime import datetime

import pytest

from application.evaluation.replay import ReplayDefaults
from application.growth.tune_measure import (
    MAX_SERVED_QUESTIONS, CaptureFailed, Replayed, TuneMeasure,
)
from domain.chunking.fragment import Fragment
from domain.evaluation.tuning import MeasureQuestion, is_hit
from domain.growth.gaps import GapQuestion, GapSummary
from domain.growth.records import SearchRecord
from domain.retrieval.passage import HydratedFragment
from domain.retrieval.query import Query
from domain.retrieval.result import Result
from domain.retrieval.search_config import SearchParams
from shared.exceptions import JobCancelled

DEFAULTS = ReplayDefaults(weights={"dense": 1.0, "sparse": 1.0, "lexical": 1.0}, rrf_k=60,
                          strategy_limit=150, strategy_timeout=5, default_top=8,
                          rerank_candidates=12, rerank_min_top_score=0.05,
                          sparse_min_top_score=0.05)
DENSE = SearchParams.of(("dense",), {"dense": 1.0}, 60, 0.05, 12)
BOTH = SearchParams.of(("dense", "lexical"), {"dense": 1.0, "lexical": 1.0}, 60, 0.05, 12)


def _hydrated(key: str) -> HydratedFragment:
    book_id, _, path = key.partition(":")
    return HydratedFragment(
        fragment=Fragment(book_id=int(book_id), path=path, work_key=f"w|{key}",
                          global_order=0, text=f"<{path[1:]}>", division_title="D"),
        book_title="B", author_names=["A"], url="u")


class _Hydrator:      # fragment text "<j>" for path "pj", one work per key
    def __init__(self):
        self.asked: list[str] = []

    def hydrate(self, keys):
        self.asked.extend(keys)
        return {k: _hydrated(k) for k in keys}


class _BrokenHydrator:
    def hydrate(self, keys):
        raise RuntimeError("postgres is down")


class _Fixed:
    def __init__(self, name, rows, error: Exception | None = None):
        self.name = name
        self._rows = rows
        self._error = error

    def execute(self, query, filters, limit):
        if self._error is not None:
            raise self._error
        return [Result(book_id=b, path=p, score=s, strategy=self.name)
                for b, p, s in self._rows[:limit]]


class FakeGold:
    def __init__(self, questions: list[dict]):
        self._questions = questions

    def questions(self) -> list[dict]:
        return list(self._questions)


def _gap(gap_id: int, state: str, diagnosis: str | None = None) -> GapSummary:
    return GapSummary(id=gap_id, origin="demand", state=state, diagnosis=diagnosis,
                      label="l", distinct_questions=1, has_feedback=False,
                      created_at=datetime(2026, 11, 28), book_attempts=0)


def _record(search_id: int, question: str, norm: str) -> SearchRecord:
    return SearchRecord(question=question, params={}, hits=[], took_ms=1, status=200,
                        id=search_id, question_norm=norm)


class FakeGaps:
    def __init__(self, gaps: list[GapSummary], questions: dict[int, list[GapQuestion]],
                 evidence: dict[int, dict] | None = None):
        self._gaps = gaps
        self._questions = questions
        self._evidence = evidence or {}
        self.measured_states: list[tuple[str, ...]] = []

    def measured(self, states):
        self.measured_states.append(tuple(states))
        return [g for g in self._gaps if g.state in states]

    def questions(self, gap_id):
        return list(self._questions.get(gap_id, []))

    def evidence(self, gap_id):
        return dict(self._evidence.get(gap_id, {}))


class FakeLog:
    def __init__(self, verdicts=None, served=None, records=None):
        self._verdicts = verdicts or {}
        self._served = served or []
        self._records = records or {}
        self.served_limits: list[int] = []
        self.verdict_norms: list[list[str]] = []

    def passage_verdicts(self, norms):
        self.verdict_norms.append(list(norms))
        return {n: dict(self._verdicts[n]) for n in norms if n in self._verdicts}

    def served_questions(self, limit):
        self.served_limits.append(limit)
        return list(self._served)

    def get(self, search_id):
        return self._records.get(search_id)


class _Progress:
    def __init__(self):
        self.details: list[str] = []

    def detail(self, text):
        self.details.append(text)


def _measure(gold=(), book_ids=(11,), gaps=None, log=None, strategies=None,
             hydrator=None, progress=None) -> TuneMeasure:
    strategies = strategies or {}
    kwargs = {}
    if progress is not None:
        kwargs["progress"] = progress
    return TuneMeasure(
        gold=FakeGold(list(gold)), book_ids=lambda: list(book_ids),
        gaps=gaps or FakeGaps([], {}), log=log or FakeLog(),
        strategy_factory=lambda names: [strategies[n] for n in names],
        prepare_query=lambda text: Query(text=text),
        hydrator=hydrator or _Hydrator(), defaults=DEFAULTS, **kwargs)


def _gold(qid: str, anchors: list[int], contains: str = "<1>") -> dict:
    return {"id": qid, "kind": "phrase", "question": f"question {qid}",
            "expect": {"contains": contains}, "anchor_books": anchors}


def test_gold_questions_need_every_anchor_book_ingested():
    measure = _measure(gold=[_gold("g1", [11]), _gold("g2", [11, 12])], book_ids=[11])
    questions, _, _ = measure.questions()
    assert questions == [MeasureQuestion("g1", "question g1", "gold",
                                         expect={"contains": "<1>"}, anchor_books=(11,))]


def test_the_set_holds_gold_then_gaps_then_served_deduplicated_by_question():
    gaps = FakeGaps([_gap(4, "open"), _gap(5, "closed")],
                    {4: [GapQuestion(_record(40, "Que é ética?", "que é ética"), None)],
                     5: [GapQuestion(_record(50, "que é ética", "que é ética"), None)]})
    log = FakeLog(served=[("Que é ética", "que é ética"), ("Quem é Kant?", "quem é kant")])
    measure = _measure(gold=[_gold("g1", [11])], gaps=gaps, log=log)
    questions, _, _ = measure.questions()
    assert [q.kind for q in questions] == ["gold", "gap", "served"]
    ethics = questions[1]
    assert ethics == MeasureQuestion("q:que é ética", "que é ética", "gap", norm="que é ética",
                                     gap_id=5, gap_state="closed")
    assert questions[2] == MeasureQuestion("q:quem é kant", "Quem é Kant?", "served",
                                           norm="quem é kant")
    assert gaps.measured_states == [("closed", "open", "diagnosed")]
    assert log.served_limits == [MAX_SERVED_QUESTIONS] and MAX_SERVED_QUESTIONS == 200


def test_covered_gaps_are_the_open_and_diagnosed_ones_with_a_question():
    gaps = FakeGaps([_gap(4, "open"), _gap(5, "closed"), _gap(6, "diagnosed", "misranked")],
                    {4: [GapQuestion(_record(40, "a", "a"), None)],
                     5: [GapQuestion(_record(50, "b", "b"), None)]})
    _, _, covered = _measure(gaps=gaps).questions()
    assert covered == [4]


def test_a_misranked_gap_lends_its_diagnosis_to_the_last_judged_question():
    gaps = FakeGaps([_gap(6, "diagnosed", "misranked")],
                    {6: [GapQuestion(_record(100, "a", "a"), None),
                         GapQuestion(_record(101, "b", "b"), None)]},
                    {6: {"relevant": ["2:x"], "questions": [100, 101]}})
    log = FakeLog(verdicts={"a": {(2, "y"): "partial"}})
    _, verdicts, covered = _measure(gaps=gaps, log=log).questions()
    assert verdicts["b"][(2, "x")] == "relevant"
    assert verdicts.get("a", {}) == {(2, "y"): "partial"}
    assert sorted(log.verdict_norms[0]) == ["a", "b"] and covered == [6]


def test_the_last_judged_search_is_read_from_the_log_when_the_gap_holds_a_newer_one():
    gaps = FakeGaps([_gap(6, "diagnosed", "misranked")],
                    {6: [GapQuestion(_record(105, "b", "b"), None)]},
                    {6: {"relevant": ["2:x:y"], "questions": [101]}})
    log = FakeLog(records={101: _record(101, "b?", "b")})
    _, verdicts, _ = _measure(gaps=gaps, log=log).questions()
    assert verdicts == {"b": {(2, "x:y"): "relevant"}}


def test_a_client_mark_is_never_downgraded_by_the_evidence():
    # The client marked 2:x as used for "b"; a later judge said `irrelevant`,
    # which the log's precedence (client > relevant > partial > irrelevant)
    # already folded under `client`. The diagnosis' evidence says `relevant`.
    gaps = FakeGaps([_gap(6, "diagnosed", "misranked")],
                    {6: [GapQuestion(_record(101, "b", "b"), None)]},
                    {6: {"relevant": ["2:x", "2:z"], "questions": [101]}})
    log = FakeLog(verdicts={"b": {(2, "x"): "client", (2, "z"): "irrelevant"}})
    questions, verdicts, _ = _measure(gaps=gaps, log=log).questions()
    assert verdicts["b"] == {(2, "x"): "client", (2, "z"): "relevant"}
    assert is_hit(questions[0], None, [(2, "x")], verdicts["b"])


def test_a_strategy_failure_during_capture_is_a_capture_failure():
    measure = _measure(strategies={"dense": _Fixed("dense", [], RuntimeError("qdrant down"))})
    question = MeasureQuestion("q:n", "q", "served", norm="n")
    with pytest.raises(CaptureFailed, match="qdrant down"):
        measure.capture([question], ("dense",))


def test_a_cancelled_job_is_not_a_capture_failure():
    measure = _measure(strategies={"dense": _Fixed("dense", [], JobCancelled("j"))})
    with pytest.raises(JobCancelled):
        measure.capture([MeasureQuestion("q:n", "q", "served", norm="n")], ("dense",))


def test_capture_queries_each_named_strategy_once_and_reports_progress():
    progress = _Progress()
    measure = _measure(strategies={"dense": _Fixed("dense", [(11, "p1", 0.5)]),
                                   "lexical": _Fixed("lexical", [(11, "p2", 0.4)])},
                       progress=progress)
    questions = [MeasureQuestion("q:a", "a", "served", norm="a"),
                 MeasureQuestion("q:b", "b", "served", norm="b")]
    captured = measure.capture(questions, ("dense",))
    assert captured == {"q:a": {"dense": [[11, "p1", 0.5]]},
                        "q:b": {"dense": [[11, "p1", 0.5]]}}
    assert progress.details == ["capturing 1/2", "capturing 2/2"]


def _rows(paths: list[int]) -> list[list]:
    return [[11, f"p{j}", 1.0 - j / 100] for j in paths]


def test_replay_ranks_gold_and_keeps_the_top_eight_of_every_question():
    gold_q = MeasureQuestion("g1", "question g1", "gold", expect={"contains": "<3>"},
                             anchor_books=(11,))
    gap_q = MeasureQuestion("q:n", "n", "gap", norm="n", gap_id=4, gap_state="open")
    captured = {"g1": {"dense": _rows([1, 3, 5])},
                "q:n": {"dense": _rows(list(range(10, 22)))}}
    replayed = _measure().replay(DENSE, [gold_q, gap_q], captured)
    assert isinstance(replayed, Replayed)
    assert replayed.ranks == {"g1": 2}
    assert len(replayed.top["q:n"]) == 8
    assert [p.fragment.path for p in replayed.top["q:n"]] == [f"p{j}" for j in range(10, 18)]
    assert [p.fragment.path for p in replayed.top["g1"]] == ["p1", "p3", "p5"]


def test_replay_follows_the_configuration_strategies_and_weights():
    q = MeasureQuestion("q:n", "n", "served", norm="n")
    captured = {"q:n": {"dense": _rows([1, 2]), "lexical": _rows([2, 1])}}
    measure = _measure()
    dense_only = measure.replay(DENSE, [q], captured)
    lexical_heavy = SearchParams.of(("dense", "lexical"), {"dense": 1.0, "lexical": 3.0},
                                    60, 0.05, 12)
    fused = measure.replay(lexical_heavy, [q], captured)
    assert [p.fragment.path for p in dense_only.top["q:n"]] == ["p1", "p2"]
    assert [p.fragment.path for p in fused.top["q:n"]] == ["p2", "p1"]


def test_replay_hydrates_each_passage_once_across_candidates():
    inner = _Hydrator()
    measure = _measure(hydrator=inner)
    q = MeasureQuestion("q:n", "n", "served", norm="n")
    captured = {"q:n": {"dense": _rows([1, 2, 3]), "lexical": _rows([3, 4])}}
    measure.replay(DENSE, [q], captured)
    measure.replay(BOTH, [q], captured)
    assert sorted(inner.asked) == ["11:p1", "11:p2", "11:p3", "11:p4"]


def test_a_hydration_failure_during_replay_is_a_capture_failure():
    measure = _measure(hydrator=_BrokenHydrator())
    q = MeasureQuestion("q:n", "n", "served", norm="n")
    with pytest.raises(CaptureFailed, match="postgres is down"):
        measure.replay(DENSE, [q], {"q:n": {"dense": _rows([1])}})


def test_replaying_a_strategy_that_was_not_captured_is_a_capture_failure():
    # Never replay a missing ranking as an empty one: the run is not measured.
    q = MeasureQuestion("q:n", "n", "served", norm="n")
    with pytest.raises(CaptureFailed, match="lexical"):
        _measure().replay(BOTH, [q], {"q:n": {"dense": _rows([1])}})
    with pytest.raises(CaptureFailed, match="q:n"):
        _measure().replay(DENSE, [q], {})


def test_a_failure_without_a_message_is_named_by_its_type():
    measure = _measure(strategies={"dense": _Fixed("dense", [], RuntimeError())})
    with pytest.raises(CaptureFailed, match="^RuntimeError$"):
        measure.capture([MeasureQuestion("q:n", "n", "served", norm="n")], ("dense",))

    class _Silent:
        def hydrate(self, keys):
            raise ConnectionError()

    with pytest.raises(CaptureFailed, match="^ConnectionError$"):
        _measure(hydrator=_Silent()).replay(
            DENSE, [MeasureQuestion("q:n", "n", "served", norm="n")],
            {"q:n": {"dense": _rows([1])}})


def test_the_container_measures_and_diagnoses_only_completed_books():
    """A book row exists from stage 3 on, before its vectors: the measurement
    set and the diagnosis read the completed ones; candidate exclusion keeps
    every book row (Fase 2, parked)."""
    import inspect
    import re

    import presentation.container as container

    source = re.sub(r"\s+", " ", inspect.getsource(container.build))
    assert "TuneMeasure( gold=gold_files, book_ids=books.completed_ids," in source
    assert "DiagnoseGaps(gaps=gaps, search=search_acervo, book_ids=books.completed_ids)" in source
    assert "ChooseBook(finder=GutendexFinder(discover_books), ingested=books.all_ids" in source
