"""The pure rules of the daily gap analysis (spec 6.4): the stage, the
fingerprint, when a gap is due, the first relevant rank, what to judge, the
causes and the summary."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from domain.growth.analysis import (
    JUDGE_CALLS, JUDGE_PER_CALL, MAX_AGE, MIND_PATHS, PATHS, TOP, analysis_stage, causes,
    fingerprint, first_relevant, is_due, served_by, summarise, to_judge,
)

NOW = datetime(2026, 12, 10, 12, 0, tzinfo=timezone.utc)


def test_the_paths_and_limits():
    assert PATHS == ("dense", "lexical", "sparse", "active", "active+rerank12",
                     "active+rerank40", "concept", "claim", "active+concept", "active+claim")
    assert MIND_PATHS == ("concept", "claim", "active+concept", "active+claim")
    assert (TOP, JUDGE_PER_CALL, JUDGE_CALLS) == (8, 24, 2)
    assert MAX_AGE == timedelta(days=7)


@pytest.mark.parametrize("phase, stage", [
    (None, "baseline"), ("pending", "after_ingest"), ("annotated", "after_ingest"),
    ("related", "after_mind"), ("projected", "after_mind")])
def test_the_stage_follows_the_latest_books_mind(phase, stage):
    assert analysis_stage(phase) == stage


def test_the_fingerprint_ignores_order_and_question_spelling():
    a = fingerprint(3, ["O que é a ética?", "Kant"], [(2, "pending"), (1, "related")])
    b = fingerprint(3, ["kant", "o que é a ética"], [(1, "related"), (2, "pending")])
    assert a == b and len(a) == 64


def test_the_fingerprint_changes_with_config_questions_or_mind():
    base = fingerprint(3, ["kant"], [(1, "pending")])
    assert fingerprint(4, ["kant"], [(1, "pending")]) != base
    assert fingerprint(None, ["kant"], [(1, "pending")]) != base
    assert fingerprint(3, ["kant", "hume"], [(1, "pending")]) != base
    assert fingerprint(3, ["kant"], [(1, "annotated")]) != base
    assert fingerprint(3, ["kant"], []) != base


def test_a_gap_is_due_without_a_last_analysis_on_a_new_mark_or_after_a_week():
    assert is_due(None, "f", NOW)
    assert not is_due(("f", NOW - timedelta(days=6)), "f", NOW)
    assert is_due(("g", NOW - timedelta(days=1)), "f", NOW)
    assert is_due(("f", NOW - timedelta(days=7)), "f", NOW)


def test_first_relevant_is_the_rank_of_the_first_relevant_or_client_key():
    top = [(1, "a"), (1, "b"), (2, "c")]
    assert first_relevant(top, {(1, "a"): "irrelevant", (1, "b"): "relevant"}) == 2
    assert first_relevant(top, {(1, "a"): "client"}) == 1
    # A partial is not relevant; an unjudged key makes the answer unknown.
    assert first_relevant(top, {(1, "a"): "partial", (1, "b"): "irrelevant"}) == "unknown"
    assert first_relevant(top, {(1, "a"): "partial", (1, "b"): "irrelevant",
                                (2, "c"): "irrelevant"}) is None
    assert first_relevant([], {}) is None


def test_to_judge_is_the_union_of_unjudged_keys_best_rank_first():
    paths = {"active": [(1, "a"), (1, "b"), (1, "c")],
             "dense": [(1, "c"), (2, "x")],
             "claim": [(3, "y")]}
    verdicts = {(1, "a"): "irrelevant"}
    # Rank 1: (1, "c") from dense (PATHS order before claim), then (3, "y");
    # rank 2: (2, "x") from dense, then (1, "b") from active (PATHS order).
    assert to_judge(paths, verdicts) == [[(1, "c"), (3, "y"), (2, "x"), (1, "b")]]
    # An excluded key takes no slot and moves no other key's rank.
    assert to_judge(paths, verdicts, exclude={(1, "c")}) == [[(3, "y"), (2, "x"), (1, "b")]]


def test_to_judge_looks_at_the_top_eight_only_and_chunks_at_most_twice():
    paths = {name: [(i, f"{name}{r}") for r in range(12)]
             for i, name in enumerate(PATHS)}
    chunks = to_judge(paths, {})
    assert [len(c) for c in chunks] == [JUDGE_PER_CALL, JUDGE_PER_CALL]
    assert all(key[1][-1] in "01234567" and len(key[1]) - len(PATHS[key[0]]) == 1
               for chunk in chunks for key in chunk)
    assert chunks[0][:3] == [(0, "dense0"), (1, "lexical0"), (2, "sparse0")]
    assert to_judge({"dense": [(1, "a")]}, {(1, "a"): "relevant"}) == []


def _row(rank=None, empty=False, deep_rank=None):
    return {"rank": rank, "empty": empty, "deep_rank": deep_rank}


def test_causes_read_the_question_and_the_paths():
    row = {"lexical": _row(empty=True), "dense": _row(deep_rank=20),
           "active": _row(), "active+rerank40": _row(3)}
    assert causes("Kant or Hume", row) == [
        "lexical_empty", "or_operator", "dense_deep", "rerank_rescues"]
    assert causes("ética -kant", {"dense": _row(1)}) == ["minus_operator"]
    assert causes("-kant", {"dense": _row(1)}) == ["minus_operator"]
    assert causes("pre-kantian ordinal", {"dense": _row(1)}) == []


def test_dense_deep_needs_the_relevant_passage_below_the_top():
    assert causes("q", {"dense": _row(2, deep_rank=2)}) == []
    assert causes("q", {"dense": _row("unknown", deep_rank=9)}) == ["dense_deep"]


def test_mind_rescues_and_nobody():
    rescued = {"dense": _row(), "active": _row(), "claim": _row(4)}
    assert causes("q", rescued) == ["mind_rescues"]
    assert causes("q", {"dense": _row(), "active": _row()}) == ["nobody"]
    # Something unjudged: nobody is not proven.
    assert causes("q", {"dense": _row(), "active": _row("unknown")}) == []
    # A non-mind path serves: the mind rescued nothing.
    assert causes("q", {"dense": _row(2), "claim": _row(1)}) == []


def _analysis(id_, gap_id, stage, ranks: dict[str, dict[str, object]], causes_=None):
    rows = [{"question_norm": q, "path": p, "rank": r, "causes": (causes_ or {}).get(q, [])}
            for q, by_path in ranks.items() for p, r in by_path.items()]
    return {"id": id_, "gap_id": gap_id, "stage": stage, "rows": rows}


def test_served_by_lists_the_paths_that_serve_a_question_in_paths_order():
    a = _analysis(1, 1, "baseline", {"q1": {"claim": 2, "dense": None},
                                     "q2": {"dense": 3, "active": "unknown"}})
    assert served_by(a["rows"]) == ["dense", "claim"]


def test_summarise_counts_the_newest_analysis_of_each_gap():
    analyses = [
        _analysis(1, 10, "baseline", {"q": {"dense": None, "active": None}},
                  {"q": ["nobody"]}),
        _analysis(5, 10, "after_mind", {"q": {"dense": None, "active": None, "claim": 3}},
                  {"q": ["mind_rescues"]}),
        _analysis(2, 11, "baseline", {"q": {"dense": 1, "active": 2},
                                      "r": {"dense": 5, "active": None}},
                  {"r": ["rerank_rescues"]}),
        _analysis(3, 12, "after_ingest", {"q": {"dense": None, "active": None}},
                  {"q": ["nobody", "lexical_empty"]}),
    ]
    out = summarise(analyses)
    assert out["gaps"] == 3
    assert out["paths"]["dense"] == {"served": 1, "median_rank": 3}
    assert out["paths"]["active"] == {"served": 1, "median_rank": 2}
    assert out["paths"]["claim"] == {"served": 1, "median_rank": 3}
    assert out["paths"]["sparse"] == {"served": 0, "median_rank": None}
    assert out["mind_helped"] == [10]
    assert out["unserved"] == [12]
    assert out["causes"] == {"mind_rescues": 1, "rerank_rescues": 1, "nobody": 1,
                             "lexical_empty": 1}
    assert out["by_stage"]["baseline"]["gaps"] == 2
    assert out["by_stage"]["baseline"]["paths"]["dense"] == {"served": 1, "median_rank": 3}
    assert out["by_stage"]["after_mind"]["paths"]["claim"]["served"] == 1


def test_the_mind_did_not_help_when_a_plain_path_also_serves():
    analyses = [_analysis(1, 10, "after_mind", {"q": {"dense": 4, "claim": 1}})]
    assert summarise(analyses)["mind_helped"] == []
    assert summarise([])["gaps"] == 0 and summarise([])["unserved"] == []


def test_each_analysed_gap_is_a_diary_event():
    from domain.growth.diary import EVENT_KINDS, GrowthEvent, analysis_events

    assert "gap_analysed" in EVENT_KINDS
    out = analysis_events([{"gap_id": 4, "stage": "after_mind", "served_by": ["claim"]},
                           {"stage": "baseline"}, "junk"])
    assert out == [GrowthEvent("gap_analysed", gap_id=4,
                               data={"stage": "after_mind", "served_by": ["claim"]})]
    assert analysis_events([]) == []


def test_the_analysis_budget_defaults_to_forty_calls_within_zero_to_a_thousand():
    from domain.growth.settings import GrowthSettings

    assert GrowthSettings().analysis_llm_calls == 40
    assert GrowthSettings(analysis_llm_calls=0).validate(("codex",)) == []
    assert GrowthSettings(analysis_llm_calls=1000).validate(("codex",)) == []
    for bad in (-1, 1001):
        assert GrowthSettings(analysis_llm_calls=bad).validate(("codex",)) == [
            f"analysis_llm_calls must be between 0 and 1000, got {bad}"]


def test_an_unavailable_path_is_unknown_never_a_judged_miss():
    """A mind strategy that failed says nothing: no `nobody`, no `mind_rescues`."""
    down = {"rank": "unknown", "empty": True, "unavailable": True}
    row = {"dense": _row(), "active": _row(), "claim": dict(down), "active+claim": dict(down)}
    assert causes("q", row) == []
    assert served_by([{"path": "claim", "rank": "unknown"}]) == []
    row["concept"] = _row(2)
    assert causes("q", row) == ["mind_rescues"]


def test_a_rescue_needs_a_judged_miss_not_an_unknown():
    """An unjudged (or unavailable) plain path might serve: no rescue rests on it."""
    unknown = {p: _row("unknown") for p in ("dense", "lexical", "sparse", "active",
                                             "active+rerank12", "active+rerank40")}
    assert causes("q", {**unknown, "concept": _row(1)}) == []
    one_unknown = {"dense": _row(), "active": _row(), "lexical": _row("unknown"),
                   "claim": _row(2)}
    assert causes("q", one_unknown) == []
    down = {"dense": _row(), "active": {"rank": "unknown", "unavailable": True},
            "claim": _row(2)}
    assert causes("q", down) == []
    # rerank_rescues: `active` unknown or absent is no proven miss.
    assert causes("q", {"active": _row("unknown"), "active+rerank12": _row(1)}) == []
    assert causes("q", {"active+rerank12": _row(1)}) == []
    assert causes("q", {"active": _row(), "active+rerank12": _row(1)}) == ["rerank_rescues"]


def test_the_mind_did_not_help_when_a_plain_path_is_unknown():
    analyses = [_analysis(1, 10, "after_mind",
                          {"q": {p: "unknown" for p in ("dense", "lexical", "sparse", "active")}
                           | {"concept": 1}}),
                _analysis(2, 11, "after_mind",
                          {"q": {"dense": None, "active": None, "claim": 3},
                           "r": {"dense": "unknown", "active": None, "claim": None}}),
                _analysis(3, 12, "after_mind", {"q": {"dense": None, "active": None,
                                                      "concept": 2}})]
    assert summarise(analyses)["mind_helped"] == [12]


def test_a_mark_with_unavailable_paths_never_matches_a_whole_one():
    whole = fingerprint(3, ["kant"], [(1, "pending")])
    assert fingerprint(3, ["kant"], [(1, "pending")], unavailable=()) == whole
    partial = fingerprint(3, ["kant"], [(1, "pending")], unavailable=("claim", "active+claim"))
    assert partial != whole
    assert partial == fingerprint(3, ["kant"], [(1, "pending")],
                                  unavailable=("active+claim", "claim"))
