"""`tools/evaluate_annotations.py`: the gold set of annotated fragments, and the
report that measures the LLM annotation against it.

Precision is measured over pairs: a gold claim is paired with a predicted one
when their quotes `match`. A gold claim with no pair counts against coverage,
never against precision, so the two numbers answer different questions — did
the annotator find the claim, and when it did, did it read it right.
"""
from __future__ import annotations

from collections import Counter

import pytest

from domain.annotation.drafts import SPEAKERS, STANCES
from evaluate_annotations import (
    GOLD, GoldError, check_anchors, load_gold, match, pair, render, report,
)


def test_match_rules():
    # one contains the other, after normalisation (case, quotes, spaces)
    assert match("the interest of the stronger", "justice is nothing else than "
                 "the interest of the stronger")
    assert match("Justice is nothing else than the INTEREST of the stronger, "
                 "he said", "justice is nothing else than the interest")
    assert match("“Being is  evidently\nnot a real predicate”",
                 '"being is evidently not a real predicate"')
    # >= 50% of the smaller one's words in common, in any order
    assert match("habit is the fly-wheel of society", "society has habit as its "
                 "enormous fly-wheel")
    assert not match("habit keeps the miner in darkness", "the world has no "
                     "beginning in time")
    # disjoint, and empty quotes never pair
    assert not match("free will is a fact", "the soul is immortal")
    assert not match("", "anything at all")


def test_containment_is_on_word_boundaries():
    # "is immortal" sits inside "this immortal" as characters, not as words:
    # containment no longer fires, only the word overlap is left to decide
    from evaluate_annotations import _closeness
    assert _closeness("this immortal soul", "is immortal") < 1.0
    assert _closeness("the soul is immortal, he said", "is immortal") == 1.0
    # character containment alone would pair these; as words they share 1 of 3
    assert "is mortal man" in "this mortal manifold"
    assert not match("this mortal manifold", "is mortal man")
    assert match("the soul, he said, is mortal man", "is mortal man")


def _gold(book_id, *fragments):
    return {"book_id": book_id, "source": "claude-draft",
            "fragments": [{"path": p, "claims": claims, "concepts": [], "note": ""}
                          for p, claims in fragments]}


def _claim(anchor, stance="asserts", speaker="author"):
    return {"anchor": anchor, "stance": stance, "speaker": speaker}


def _pred(quote, stance="asserts", speaker="author"):
    return {"quote": quote, "stance": stance, "speaker": speaker, "speaker_name": ""}


def _run(kept_concepts, kept_claims, rejected, done=1, failed=0, finished=True,
         ok=1):
    return {"book_id": 1, "concepts_kept": kept_concepts, "claims_kept": kept_claims,
            "quotes_rejected": rejected, "fragments_done": done,
            "fragments_failed": failed, "finished": finished, "ok_fragments": ok}


def test_pair_is_one_to_one_and_prefers_the_closer_quote():
    gold = [_claim("the self is already determined"), _claim("symbolism ends in "
                                                             "proving necessity")]
    predicted = [_pred("the same rough symbolism ends in proving its absolute "
                       "necessity"),
                 _pred("if the self is already determined in one direction"),
                 _pred("if the self is already determined")]
    pairs = pair(gold, predicted)
    assert len(pairs) == 2
    assert {g["anchor"] for g, _ in pairs} == {c["anchor"] for c in gold}
    assert len({id(p) for _, p in pairs}) == 2
    # the predicted quote that contains the anchor wins over a 50% overlap
    by_anchor = {g["anchor"]: p["quote"] for g, p in pairs}
    assert "determined" in by_anchor["the self is already determined"]


def test_report_counts():
    gold = [
        _gold(1, ("1.f1", [_claim("alpha beta gamma delta", "reductio"),
                           _claim("epsilon zeta eta theta", "reports")]),
                 ("1.f2", [_claim("iota kappa lambda mu", "asserts", "editor")])),
        _gold(2, ("2.f1", [_claim("nu xi omicron pi")])),
    ]
    predicted = {
        (1, "1.f1"): [_pred("alpha beta gamma delta and more", "asserts"),
                      _pred("epsilon zeta eta theta", "reports"),
                      _pred("something nobody asked about")],
        (1, "1.f2"): [_pred("iota kappa lambda mu", "asserts", "author")],
    }
    annotated = {(1, "1.f1"), (1, "1.f2")}
    runs = [_run(6, 4, 1, done=1), _run(3, 2, 0, done=1)]

    r = report(gold, predicted, annotated, runs)

    assert r["anchor_rate"] == pytest.approx(15 / 16)
    assert r["gold_claims"] == 3              # book 2 is not annotated: left out
    assert r["paired"] == 3 and r["coverage"] == pytest.approx(1.0)
    assert r["stance_precision"] == pytest.approx(2 / 3)
    assert r["speaker_precision"] == pytest.approx(2 / 3)
    assert r["unannotated_books"] == [2]
    assert (r["ok_fragments_counted"], r["ok_fragments_annotated"]) == (2, 2)
    kinds = Counter(d["field"] for d in r["disagreements"])
    assert kinds == {"stance": 1, "speaker": 1}
    stance = next(d for d in r["disagreements"] if d["field"] == "stance")
    assert (stance["gold"], stance["predicted"], stance["path"]) == (
        "reductio", "asserts", "1.f1")
    assert r["missed"] == []

    text = render(r)
    assert "anchor_rate" in text and "reductio" in text


def test_report_counts_a_missed_claim_against_coverage_only():
    gold = [_gold(1, ("1.f1", [_claim("alpha beta gamma delta"),
                               _claim("epsilon zeta eta theta")]))]
    predicted = {(1, "1.f1"): [_pred("alpha beta gamma delta")]}
    r = report(gold, predicted, {(1, "1.f1")}, [])
    assert r["coverage"] == pytest.approx(0.5)
    assert r["stance_precision"] == pytest.approx(1.0)
    assert [m["anchor"] for m in r["missed"]] == ["epsilon zeta eta theta"]
    assert r["anchor_rate"] is None           # no runs, no rate


def test_anchor_rate_leaves_unfinished_runs_out():
    # counters are written by finish_run: a running (or killed) run is all zeros
    runs = [_run(3, 1, 1, done=4, ok=4),
            _run(0, 0, 0, done=0, finished=False, ok=7)]
    r = report([], {}, {(1, f"1.f{i}") for i in range(11)}, runs)
    assert r["anchor_rate"] == pytest.approx(4 / 5)
    assert (r["runs_counted"], r["runs_unfinished"]) == (1, 1)
    assert (r["ok_fragments_counted"], r["ok_fragments_annotated"]) == (4, 11)


def test_anchor_rate_leaves_out_finished_runs_without_fragment_counters():
    # before 55190a1 a finished run stored 0 kept and 0 fragments next to its
    # real rejections: counting it would pull the rate toward 0
    runs = [_run(8, 2, 0, done=5, ok=5),
            _run(0, 0, 30, done=0, failed=0, ok=12)]
    r = report([], {}, set(), runs)
    assert r["anchor_rate"] == pytest.approx(1.0)
    assert (r["runs_counted"], r["runs_without_counters"]) == (1, 1)
    assert r["quotes_rejected"] == 0
    # a run whose every fragment failed did record counters and still counts
    r = report([], {}, set(), [_run(0, 0, 0, done=0, failed=3, ok=0)])
    assert r["runs_counted"] == 1 and r["anchor_rate"] is None


def test_report_without_annotations_says_so():
    gold = [_gold(1, ("1.f1", [_claim("alpha beta gamma delta")]))]
    r = report(gold, {}, set(), [])
    assert r["gold_claims"] == 0 and r["paired"] == 0
    assert r["coverage"] is None and r["stance_precision"] is None
    assert r["unannotated_books"] == [1]
    assert "no annotations for these books" in render(r)


def test_check_anchors_flags_what_is_not_literal():
    gold = [_gold(1, ("1.f1", [_claim("the soul is immortal"),
                               _claim("the soul lives forever"),
                               _claim("is immortal")]),
                 ("1.f9", [_claim("whatever it is here")]))]
    texts = {(1, "1.f1"): "Socrates said: the soul is immortal, and the soul "
                          "is immortal."}
    problems = check_anchors(gold, texts)
    assert any("1.f9" in p and "no such fragment" in p for p in problems)
    assert any("lives forever" in p and "not in the fragment" in p for p in problems)
    assert any("'is immortal'" in p and "words" in p for p in problems)
    assert any("'the soul is immortal'" in p and "more than once" in p
               for p in problems)


def test_gold_files_are_well_formed():
    gold = load_gold(GOLD)
    books = Counter()
    for entry in gold:
        assert entry["source"] in ("claude-draft", "human")
        for fragment in entry["fragments"]:
            books[entry["book_id"]] += 1
            assert fragment["claims"], fragment["path"]
            assert fragment["note"].strip(), fragment["path"]
            for claim in fragment["claims"]:
                assert claim["stance"] in STANCES
                assert claim["speaker"] in SPEAKERS
                assert 3 <= len(claim["anchor"].split()) <= 25, claim["anchor"]
    assert sum(books.values()) == 30
    assert books[56852] >= 6 and books[60333] >= 6
    assert set(books) == {56852, 60333, 57628, 4280, 4363, 55201, 55761}


def test_load_gold_rejects_a_file_named_for_another_book(tmp_path):
    (tmp_path / "7.json").write_text(
        '{"book_id": 8, "source": "human", "fragments": []}', encoding="utf-8")
    with pytest.raises(GoldError):
        load_gold(tmp_path)


@pytest.mark.live
def test_gold_anchors_are_literal():
    from evaluate_annotations import fetch_fragments

    gold = load_gold(GOLD)
    texts = fetch_fragments(sorted({entry["book_id"] for entry in gold}))
    assert check_anchors(gold, texts) == []
