"""`AnalyseGaps`, the daily `gap_analysis` job (spec 6.4), over fakes: which
gaps are analysed and in what order, the ten paths per question, the judge
within its budget, what is saved, and how quota and outages end a run."""
from __future__ import annotations

import copy
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from application.evaluation.replay import ReplayDefaults
from application.growth.analyse_gaps import STAGES, AnalyseGaps
from application.growth.budget import LlmBudget
from application.growth.diary import GrowthDiary
from domain.chunking.fragment import Fragment
from domain.growth.analysis import PATHS
from domain.growth.gaps import GapQuestion, GapSummary
from domain.growth.records import SearchRecord
from domain.retrieval.passage import HydratedFragment
from domain.retrieval.query import Query
from domain.retrieval.result import Result
from domain.retrieval.search_config import SearchParams
from shared.exceptions import JobCancelled, QuotaExhausted

NOW = datetime(2026, 12, 10, 12, 0, tzinfo=timezone.utc)
T0 = datetime(2026, 11, 1, tzinfo=timezone.utc)

DEFAULTS = ReplayDefaults(weights={"dense": 1.0, "lexical": 1.0, "sparse": 1.0}, rrf_k=60,
                          strategy_limit=150, strategy_timeout=5.0, default_top=8,
                          rerank_candidates=12, rerank_min_top_score=0.0,
                          sparse_min_top_score=0.0)
ACTIVE = SearchParams.of(("dense", "lexical"), {"dense": 1.0, "lexical": 1.2}, 60, 0.05, 12)


# --- fakes -----------------------------------------------------------------

class Strategy:
    def __init__(self, name, by_question=None, error=None):
        self.name = name
        self.by_question = by_question or {}
        self.error = error
        self.limits = []

    def execute(self, query, filters, limit):
        self.limits.append(limit)
        if self.error is not None:
            raise self.error
        keys = self.by_question.get(query.text, [])
        return [Result(book_id=b, path=p, score=1.0 / (i + 1), strategy=self.name)
                for i, (b, p) in enumerate(keys[:limit])]


class Hydrator:
    def hydrate(self, keys):
        out = {}
        for key in keys:
            book, _, path = key.partition(":")
            out[key] = HydratedFragment(
                Fragment(book_id=int(book), path=path, work_key=f"w{book}", global_order=0,
                         text=f"text of {key}"), f"Book {book}", [], "")
        return out


class Reranker:
    def __init__(self, best):
        self.best = best
        self.calls = 0

    def score(self, question, texts):
        self.calls += 1
        return [1.0 if t == f"text of {self.best}" else 0.1 for t in texts]


class Gaps:
    def __init__(self, gaps, questions, evidence=None):
        self.gaps = gaps
        self._questions = questions
        self._evidence = evidence or {}
        self.asked = None

    def measured(self, states):
        self.asked = states
        return list(self.gaps)

    def questions(self, gap_id):
        return list(self._questions.get(gap_id, []))

    def evidence(self, gap_id):
        return self._evidence.get(gap_id, {})


class Books:
    def __init__(self, by_gap=None):
        self.by_gap = by_gap or {}

    def gap_books(self, gap_id):
        return list(self.by_gap.get(gap_id, []))


class Store:
    def __init__(self, last=None):
        self._last = last or {}
        self.saved = []

    def last(self, gap_id):
        return self._last.get(gap_id)

    def save(self, job_id, gap_id, stage, fingerprint, config_version, books, summary, rows):
        self.saved.append(dict(job_id=job_id, gap_id=gap_id, stage=stage,
                               fingerprint=fingerprint, config_version=config_version,
                               books=books, summary=summary, rows=rows))
        return len(self.saved)

    def latest(self, gap_ids=None):
        return [{"id": i + 1, "gap_id": s["gap_id"], "stage": s["stage"], "rows": s["rows"]}
                for i, s in enumerate(self.saved)]

    def for_gap(self, gap_id, limit=20):
        return []


class Log:
    def __init__(self, verdicts=None, records=None):
        self.verdicts = verdicts or {}
        self.records = records or {}

    def passage_verdicts(self, norms):
        return {n: dict(self.verdicts[n]) for n in norms if n in self.verdicts}

    def get(self, search_id):
        return self.records.get(search_id)


class JudgeSearch:
    """`judge_passages`: spends one judge call and writes a verdict per passage."""

    def __init__(self, log, relevant=(), error=None, unrecorded=False):
        self.log = log
        self.relevant = set(relevant)
        self.error = error
        self.unrecorded = unrecorded
        self.calls = []

    def judge_passages(self, question, params, origin, passages, judge, budget):
        self.calls.append(dict(question=question, params=params, origin=origin,
                               keys=[(p.fragment.book_id, p.fragment.path) for p in passages]))
        budget.spend("judge")
        if self.error is not None:
            raise self.error
        if self.unrecorded:
            return SimpleNamespace(judgement=None)
        if getattr(self, "silent", False):
            return SimpleNamespace(judgement=object())
        marks = self.log.verdicts.setdefault(question.lower(), {})
        for p in passages:
            key = (p.fragment.book_id, p.fragment.path)
            marks[key] = "relevant" if key in self.relevant else "irrelevant"
        return SimpleNamespace(judgement=object())


class Ledger:
    def __init__(self):
        self.calls = []

    def llm_used(self, cycle_id):
        return sum(1 for c, _ in self.calls if c == cycle_id)

    def add_llm_call(self, cycle_id, role):
        self.calls.append((cycle_id, role))


class Events:
    def __init__(self):
        self.saved = []

    def add(self, cycle_id, events):
        self.saved.append((cycle_id, list(events)))
        return len(events)


class Sync:
    def __init__(self, error=None):
        self.error = error
        self.progress = None
        self.reporters = []

    def __call__(self):
        self.reporters.append(self.progress)
        if self.error is not None:
            raise self.error
        return {"added": 2, "removed": 0, "total": 2}


class Progress:
    def __init__(self):
        self.planned, self.begun, self.ended, self.advanced = [], [], 0, 0

    def plan(self, labels): self.planned = list(labels)
    def begin_stage(self, label, total=None): self.begun.append(label)
    def end_stage(self, summary=""): self.ended += 1
    def set_total(self, total): pass
    def advance(self, amount=1): self.advanced += 1
    def detail(self, text): pass
    def note(self, text): pass


def _gap(gap_id, origin="demand", created=T0):
    return GapSummary(gap_id, origin, "diagnosed", "missing", f"gap {gap_id}", 1, False,
                      created, 0)


def _question(text, search_id=1):
    return GapQuestion(SearchRecord(question=text, params={}, hits=[], took_ms=0, status=200,
                                    id=search_id, question_norm=text.lower(),
                                    ts=T0), None)


DENSE = [(1, f"d{i}") for i in range(12)]


def _world(**over):
    log = over.pop("log", None) or Log({"q1": {k: "irrelevant" for k in DENSE}
                                        | {(2, "s"): "irrelevant", (3, "c"): "relevant"}})
    strategies = over.pop("strategies", None) or {
        "dense": Strategy("dense", {"q1": DENSE}),
        "lexical": Strategy("lexical", {}),
        "sparse": Strategy("sparse", {"q1": [(2, "s")]}),
        "concept": Strategy("concept", {"q1": [(3, "c")]}),
        "claim": Strategy("claim", {"q1": [(3, "c"), (1, "d0")]}),
    }
    reranker = over.pop("reranker", None) or Reranker("1:d5")
    loads = []
    w = SimpleNamespace(log=log, strategies=strategies, reranker=reranker, loads=loads,
                        gaps=over.pop("gaps", None) or Gaps([_gap(7)], {7: [_question("q1")]}),
                        books=over.pop("books", None) or Books({7: [(11, "related")]}),
                        store=over.pop("store", None) or Store(),
                        events=Events(), sync=over.pop("sync", None) or Sync(),
                        ledger=Ledger(), progress=Progress())
    w.judge_search = over.pop("judge_search", None) or JudgeSearch(log)

    def load():
        loads.append(1)
        return reranker

    w.use_case = AnalyseGaps(
        gaps=w.gaps, books=w.books, store=w.store, log=w.log, judge_search=w.judge_search,
        base_strategies=lambda: [strategies[n] for n in ("dense", "lexical", "sparse")],
        mind_strategies=lambda: [strategies["concept"], strategies["claim"]],
        prepare_query=lambda q: Query(text=q), hydrator=Hydrator(), defaults=DEFAULTS,
        active=SimpleNamespace(current=lambda: (ACTIVE, 3)), reranker=load,
        sync_claims=w.sync, diary=GrowthDiary(w.events), now=lambda: NOW,
        progress=w.progress)
    assert not over, over
    return w


def _run(w, limit=40, **kwargs):
    return w.use_case(object(), LlmBudget(w.ledger, "job-1", limit), **kwargs)


def _rows(w, index=0):
    return {r["path"]: r for r in w.store.saved[index]["rows"]}


# --- tests -----------------------------------------------------------------

def test_the_run_plans_and_opens_its_three_stages():
    w = _world()
    out = _run(w)
    assert STAGES == ("1/3 sync claim vectors", "2/3 analyse gaps", "3/3 summarise")
    assert w.progress.planned == list(STAGES) and w.progress.begun == list(STAGES)
    assert w.progress.ended == 3
    assert out["claim_sync"] == {"added": 2, "removed": 0, "total": 2}
    # The sync reports to the job, not to the container's reporter.
    assert w.sync.reporters == [w.progress] and w.sync.progress is None
    assert out["analysed"] == [7] and out["skipped"] == 0
    assert out["budget"] == {"limit": 40, "used": 0}
    assert out["summary"]["gaps"] == 1 and out["run_summary"]["gaps"] == 1
    assert w.gaps.asked == ("open", "diagnosed", "stuck")


def test_every_path_is_recorded_for_every_question():
    w = _world()
    _run(w)
    saved = w.store.saved[0]
    assert (saved["job_id"], saved["gap_id"], saved["stage"]) == ("job-1", 7, "after_mind")
    assert saved["config_version"] == 3 and saved["books"] == [[11, "related"]]
    rows = _rows(w)
    assert list(rows) == list(PATHS)
    assert rows["dense"]["top"] == [[1, f"d{i}"] for i in range(8)]
    assert rows["dense"]["rank"] is None and rows["dense"]["deep_rank"] is None
    assert rows["lexical"]["empty"] and rows["lexical"]["top"] == []
    assert rows["concept"]["rank"] == 1 and rows["claim"]["rank"] == 1
    assert rows["active+concept"]["rank"] is not None
    assert rows["active"]["rank"] is None
    assert all(r["question"] == "q1" and r["question_norm"] == "q1" for r in rows.values())
    assert rows["concept"]["causes"] == ["lexical_empty", "mind_rescues"]
    assert saved["summary"]["served_by"] == ["concept", "claim", "active+concept",
                                             "active+claim"]
    # The strategies are captured once, 150 deep.
    assert w.strategies["dense"].limits == [150]


def test_the_rerank_paths_load_the_cross_encoder_once():
    w = _world()
    _run(w)
    rows = _rows(w)
    # The reranker puts d5 first among the active candidates.
    assert rows["active+rerank12"]["top"][0] == [1, "d5"]
    assert rows["active+rerank40"]["top"][0] == [1, "d5"]
    assert rows["active"]["top"][0] == [1, "d0"]
    assert w.loads == [1] and w.reranker.calls == 2


def test_the_relevant_passage_below_the_top_is_dense_deep():
    log = Log({"q1": {k: "irrelevant" for k in DENSE[:8]} | {
        DENSE[9]: "relevant", (2, "s"): "irrelevant", (3, "c"): "irrelevant"}})
    w = _world(log=log)
    _run(w)
    rows = _rows(w)
    assert rows["dense"]["deep_rank"] == 10 and rows["dense"]["rank"] is None
    assert "dense_deep" in rows["dense"]["causes"]


def test_a_judged_question_spends_nothing_and_unjudged_passages_are_judged():
    w = _world()
    _run(w)
    assert w.judge_search.calls == [] and w.ledger.calls == []

    w = _world(log=Log({}))
    w.judge_search.relevant = {(3, "c")}
    out = _run(w)
    call = w.judge_search.calls[0]
    assert call["origin"] == "analysis" and call["question"] == "q1"
    assert call["params"]["analysis"] == "job-1" and call["params"]["gap"] == 7
    assert set(call["params"]["paths"]) >= {"dense", "concept", "claim"}
    # The union of every path's top 8: dense d0..d7, sparse s, concept/claim c.
    assert set(call["keys"]) == set(DENSE[:8]) | {(2, "s"), (3, "c")}
    assert len(w.judge_search.calls) == 1 and out["budget"]["used"] == 1
    assert _rows(w)["claim"]["rank"] == 1 and _rows(w)["dense"]["rank"] is None


def test_the_judge_takes_chunks_of_24_and_what_it_left_stays_unknown():
    strategies = {name: Strategy(name, {"q1": [(i, f"{name}{r}") for r in range(12)]})
                  for i, name in enumerate(("dense", "lexical", "sparse", "concept", "claim"))}
    log = Log({})
    # A judge that names none of the passages: they stay unjudged.
    judge_search = JudgeSearch(log)
    judge_search.silent = True
    w = _world(log=log, strategies=strategies, judge_search=judge_search)
    _run(w)
    # Five captured paths, eight keys each; the fused paths add none.
    assert [len(c["keys"]) for c in w.judge_search.calls] == [24, 16]
    ranks = {r["path"]: r["rank"] for r in w.store.saved[0]["rows"]}
    assert set(ranks.values()) == {"unknown"}


def test_evidence_of_the_diagnosis_counts_as_relevant():
    gaps = Gaps([_gap(7)], {7: [_question("q1", search_id=5)]},
                evidence={7: {"questions": [5], "relevant": ["1:d2"]}})
    log = Log({"q1": {k: "irrelevant" for k in DENSE} | {(2, "s"): "irrelevant",
                                                         (3, "c"): "irrelevant"}})
    w = _world(gaps=gaps, log=log)
    _run(w)
    assert _rows(w)["dense"]["rank"] == 3 and w.judge_search.calls == []


def test_an_unchanged_gap_is_skipped_until_its_mark_ages():
    w = _world()
    _run(w)
    mark = w.store.saved[0]["fingerprint"]
    fresh = _world(store=Store({7: (mark, NOW - timedelta(days=1))}))
    out = _run(fresh)
    assert out["skipped"] == 1 and out["analysed"] == [] and fresh.store.saved == []
    old = _world(store=Store({7: (mark, NOW - timedelta(days=8))}))
    assert _run(old)["analysed"] == [7]
    changed = _world(store=Store({7: ("other", NOW - timedelta(days=1))}))
    assert _run(changed)["analysed"] == [7]


def test_never_analysed_gaps_come_first_then_the_queue_order():
    gaps = Gaps([_gap(1), _gap(2), _gap(3)],
                {g: [_question("q1")] for g in (1, 2, 3)})
    store = Store({1: ("old", NOW - timedelta(days=30))})
    w = _world(gaps=gaps, store=store, books=Books())
    out = _run(w)
    assert out["analysed"] == [2, 3, 1]
    assert [s["stage"] for s in w.store.saved] == ["baseline"] * 3


def test_only_the_first_questions_of_a_gap_are_analysed():
    gaps = Gaps([_gap(7)], {7: [_question("q1", 1), _question("q2", 2), _question("q3", 3)]})
    w = _world(gaps=gaps, log=Log({"q1": {}, "q2": {}, "q3": {}}))
    _run(w, max_questions=2)
    assert {r["question"] for r in w.store.saved[0]["rows"]} == {"q1", "q2"}


def test_a_gap_without_questions_is_counted_apart_not_skipped():
    w = _world(gaps=Gaps([_gap(7), _gap(8)], {8: [_question("q1")]}))
    out = _run(w)
    assert out["no_questions"] == [7] and out["skipped"] == 0
    assert out["analysed"] == [8] and [s["gap_id"] for s in w.store.saved] == [8]
    assert "no_questions" not in _run(_world())


def test_keys_without_text_take_no_judge_slot_and_judged_counts_real_calls():
    """A key the hydrator has no text for is never sent: with every unjudged
    key of the question unhydratable, no call at all and `judged` is 0."""
    class Partial(Hydrator):
        def __init__(self, missing):
            self.missing = missing

        def hydrate(self, keys):
            return {k: v for k, v in super().hydrate(keys).items() if k not in self.missing}

    w = _world(log=Log({}))
    w.judge_search.relevant = {(3, "c")}
    w.use_case.hydrator = Partial({"1:d0", "2:s"})
    _run(w)
    sent = set(w.judge_search.calls[0]["keys"])
    assert (1, "d0") not in sent and (2, "s") not in sent
    # The fused paths, which drop d0 (no text), reach d8.
    assert sent == set(DENSE[1:9]) | {(3, "c")}
    assert w.store.saved[0]["summary"]["judged"] == 1

    everything = {f"1:d{i}" for i in range(12)} | {"2:s", "3:c"}
    w = _world(log=Log({}))
    w.use_case.hydrator = Partial(everything)
    _run(w)
    assert w.judge_search.calls == [] and w.ledger.calls == []
    assert w.store.saved[0]["summary"]["judged"] == 0


def test_the_diary_gets_one_event_per_analysis_under_the_job():
    w = _world()
    _run(w)
    (job, events), = w.events.saved
    assert job == "job-1" and [(e.kind, e.gap_id) for e in events] == [("gap_analysed", 7)]
    assert events[0].data == {"stage": "after_mind",
                              "served_by": ["concept", "claim", "active+concept",
                                            "active+claim"]}


def test_an_exhausted_budget_stops_the_run_and_saves_nothing_for_that_gap():
    gaps = Gaps([_gap(7), _gap(8)], {7: [_question("q1")], 8: [_question("q1")]})
    w = _world(gaps=gaps, log=Log({}))
    out = _run(w, limit=0)
    assert out["budget_exhausted"] is True and out["analysed"] == []
    assert w.store.saved == [] and w.judge_search.calls == []
    assert w.progress.begun[-1] == "3/3 summarise"


def test_quota_stops_the_job_with_what_was_done():
    gaps = Gaps([_gap(7), _gap(8)], {7: [_question("q1")], 8: [_question("q2")]})
    log = Log({"q1": {k: "irrelevant" for k in DENSE} | {(2, "s"): "irrelevant",
                                                         (3, "c"): "relevant"}})
    w = _world(gaps=gaps, log=log, judge_search=JudgeSearch(log, error=QuotaExhausted("q")))
    w.strategies["dense"].by_question["q2"] = [(5, "z")]
    with pytest.raises(QuotaExhausted) as raised:
        _run(w)
    assert raised.value.partial["analysed"] == [7]
    assert raised.value.partial["budget"] == {"limit": 40, "used": 1}
    assert [s["gap_id"] for s in w.store.saved] == [7]


def test_a_cancel_carries_the_partial_result():
    w = _world(sync=Sync(error=JobCancelled("stop")))
    with pytest.raises(JobCancelled) as raised:
        _run(w)
    assert raised.value.partial["analysed"] == []


def test_a_failed_claim_sync_is_noted_and_the_claim_paths_are_unavailable():
    """An index out of step with `claim` measures nothing: the claim paths
    are not run, and stand as unknown and unavailable."""
    w = _world(sync=Sync(error=RuntimeError("qdrant down")))
    out = _run(w)
    assert out["claim_sync"] == "failed: qdrant down" and out["analysed"] == [7]
    assert w.strategies["claim"].limits == []
    rows = _rows(w)
    for name in ("claim", "active+claim"):
        assert rows[name]["rank"] == "unknown" and rows[name]["unavailable"], name
    assert not rows["concept"]["unavailable"] and rows["concept"]["rank"] == 1
    assert w.store.saved[0]["summary"]["unavailable"] == ["active+claim", "claim"]


def _claim_down(concept_verdict="relevant"):
    strategies = {
        "dense": Strategy("dense", {"q1": DENSE}),
        "lexical": Strategy("lexical", {}),
        "sparse": Strategy("sparse", {"q1": [(2, "s")]}),
        "concept": Strategy("concept", {"q1": [(3, "c")]}),
        "claim": Strategy("claim", error=RuntimeError("no collection")),
    }
    log = Log({"q1": {k: "irrelevant" for k in DENSE}
               | {(2, "s"): "irrelevant", (3, "c"): concept_verdict}})
    return _world(strategies=strategies, log=log)


def test_a_failing_mind_strategy_degrades_to_an_unknown_unavailable_path():
    w = _claim_down()
    out = _run(w)
    assert out["analysed"] == [7]
    rows = _rows(w)
    for name in ("claim", "active+claim"):
        assert rows[name]["rank"] == "unknown" and rows[name]["unavailable"], name
        assert rows[name]["empty"] and rows[name]["top"] == []
    assert not rows["active+concept"]["unavailable"] and not rows["dense"]["unavailable"]
    # The concept path still served: the mind rescued, through concept only.
    assert rows["concept"]["causes"] == ["lexical_empty", "mind_rescues"]
    summary = w.store.saved[0]["summary"]
    assert summary["served_by"] == ["concept", "active+concept"]
    assert summary["unavailable"] == ["active+claim", "claim"]
    assert any("claim" in warning for warning in summary["warnings"])


def test_an_unavailable_path_never_proves_nobody():
    w = _claim_down(concept_verdict="irrelevant")
    _run(w)
    rows = _rows(w)
    assert rows["claim"]["rank"] == "unknown"
    assert rows["dense"]["causes"] == ["lexical_empty"]       # no `nobody`


def test_a_partial_analysis_does_not_make_the_mark_fresh():
    w = _claim_down()
    _run(w)
    partial_mark = w.store.saved[0]["fingerprint"]
    whole = _world()
    _run(whole)
    assert partial_mark != whole.store.saved[0]["fingerprint"]
    # Next day, the gap is analysed again rather than skipped for a week.
    again = _claim_down()
    again.store._last = {7: (partial_mark, NOW - timedelta(hours=20))}
    assert _run(again)["analysed"] == [7]


def test_a_failing_base_strategy_fails_the_gap_unsaved_and_the_next_one_runs():
    strategies = {
        "dense": Strategy("dense", error=RuntimeError("qdrant down")),
        "lexical": Strategy("lexical", {}), "sparse": Strategy("sparse", {}),
        "concept": Strategy("concept", {}), "claim": Strategy("claim", {}),
    }
    gaps = Gaps([_gap(7), _gap(8)], {7: [_question("q1")], 8: [_question("q1")]})
    w = _world(strategies=strategies, gaps=gaps)
    out = _run(w)
    assert out["analysed"] == [] and set(out["failed"]) == {7, 8}
    assert "qdrant down" in out["failed"][7] and w.store.saved == []


def test_an_unrecorded_judgement_fails_the_gap():
    log = Log({})
    w = _world(log=log, judge_search=JudgeSearch(log, unrecorded=True))
    out = _run(w)
    assert out["analysed"] == [] and 7 in out["failed"] and w.store.saved == []


def test_three_gaps_in_a_row_whose_judge_failed_stop_the_run():
    from shared.exceptions import AnnotatorUnavailable

    gaps = Gaps([_gap(g) for g in (1, 2, 3, 4)],
                {g: [_question(f"q{g}")] for g in (1, 2, 3, 4)})
    log = Log({})
    w = _world(gaps=gaps, log=log, books=Books(),
               judge_search=JudgeSearch(log, error=ValueError("malformed")))
    for s in w.strategies.values():
        s.by_question = {f"q{g}": [(g, "p")] for g in (1, 2, 3, 4)}
    with pytest.raises(AnnotatorUnavailable) as raised:
        _run(w)
    assert not isinstance(raised.value, QuotaExhausted)
    assert set(raised.value.partial["failed"]) == {1, 2, 3}


def test_a_gap_done_without_the_judge_resets_the_judge_failure_streak():
    gaps = Gaps([_gap(g) for g in (1, 2, 3, 4, 5)],
                {g: [_question(f"q{g}")] for g in (1, 2, 3, 4, 5)})
    log = Log({"q3": {(3, "p"): "irrelevant"}})
    w = _world(gaps=gaps, log=log, books=Books(),
               judge_search=JudgeSearch(log, error=ValueError("malformed")))
    for s in w.strategies.values():
        s.by_question = {f"q{g}": [(g, "p")] for g in (1, 2, 3, 4, 5)}
    out = _run(w)
    # 1, 2 fail; 3 needs no judge and is saved; 4, 5 fail: never three in a row.
    assert out["analysed"] == [3] and set(out["failed"]) == {1, 2, 4, 5}


def test_the_active_path_follows_the_active_configuration():
    w = _world()
    _run(w)
    rows = _rows(w)
    # Active is dense+lexical: sparse's passage is not in it, concept's only
    # with the concept strategy added.
    assert [2, "s"] not in rows["active"]["top"]
    assert [3, "c"] not in rows["active"]["top"] and [3, "c"] in rows["active+concept"]["top"]
    assert all(r["took_ms"] >= 0 for r in rows.values())


def test_the_use_case_is_copied_per_job_without_sharing_its_reporter():
    w = _world()
    clone = copy.copy(w.use_case)
    clone.progress = Progress()
    _run(SimpleNamespace(**{**vars(w), "use_case": clone}))
    assert w.progress.planned == []
