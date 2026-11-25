"""RelateBook with fake graph, store and judge: which pairs are sent, what the
code gate keeps, and how the run resumes."""
from __future__ import annotations

import pytest

from application.relations.relate_book import RelateBook
from domain.relations.drafts import (
    ClaimRef, PairJudgement, RelationDraft, Side, claims_fingerprint,
)
from domain.thoughts.echo import Echo
from shared.exceptions import AnnotatorUnavailable

TEXT_A = "The will is free when it follows reason alone and nothing else."
TEXT_B = "No will is free, for every choice follows from a prior cause."


def _claim(id: int, book_id: int, path: str = "1.p1", concepts=(1,),
           quote: str = "") -> ClaimRef:
    return ClaimRef(id=id, book_id=book_id, path=path, text_pt=f"claim {id}",
                    stance="asserts", speaker="author", speaker_name="",
                    quote=quote or "quote", concept_ids=frozenset(concepts),
                    concept_labels=tuple((c, f"C{c}") for c in sorted(concepts)))


def _side(book_id: int, text: str, *claims: ClaimRef, path: str = "1.p1") -> Side:
    return Side(book_id=book_id, path=path, text=text, breadcrumb="Ch. 1",
                authors=(f"Author {book_id}",), claims=tuple(claims))


class Graph:
    def __init__(self, edges):
        self.edges = edges
        self.asked = []

    def pairs_for_book(self, book_id, min_score):
        self.asked.append((book_id, min_score))
        return [e for e in self.edges if e.score >= min_score]


class Store:
    def __init__(self, sides, overlap=(), done=None):
        self._sides = sides  # {(book, path): Side}
        self._overlap = {frozenset(p) for p in overlap}
        self._done = dict(done or {})
        self.saved, self.failed, self.runs, self.finished = [], [], [], []

    def sides(self, book_id, path):
        return self._sides.get((book_id, path))

    def authors_overlap(self, a_book, b_book):
        return frozenset((a_book, b_book)) in self._overlap

    def done(self, prompt_version):
        return dict(self._done)

    def start_run(self, book_id, provider, model, prompt_version, total):
        self.runs.append((book_id, total))
        return len(self.runs)

    def save_pair(self, run_id, pair, fingerprint, relations):
        self.saved.append((pair.key, list(relations)))
        self._done[pair.key] = fingerprint

    def mark_failed(self, run_id, pair_key, fingerprint, error):
        self.failed.append((pair_key, error))

    def update_run(self, run_id, counters):
        pass

    def finish_run(self, run_id, status, counters, error=None):
        self.finished.append((status, error))


class Judge:
    provider, model, prompt_version = "fake", "fake", "r1"

    def __init__(self, answer=None, raises=None):
        self.answer = answer  # callable(pairs) -> list[PairJudgement]
        self.raises = raises
        self.calls = []

    def judge(self, pairs):
        self.calls.append([p.key for p in pairs])
        if self.raises is not None:
            raise self.raises
        return self.answer(pairs) if self.answer else [
            PairJudgement(p.key, ()) for p in pairs]


def _one_pair(a_claims, b_claims, a_book=11, b_book=2680):
    a = _side(a_book, TEXT_A, *a_claims)
    b = _side(b_book, TEXT_B, *b_claims)
    graph = Graph([Echo(f"{a_book}:1.p1", f"{b_book}:1.p1", 0.71)])
    return a, b, graph, {(a_book, "1.p1"): a, (b_book, "1.p1"): b}


def _relate(graph, store, judge, **kw) -> RelateBook:
    return RelateBook(echoes=graph, store=store, judge=judge, min_echo=0.65,
                      batch_max=4, batch_words=2400, **kw)


def _draft(key, ca, cb, qa, qb, relation="opposes"):
    return RelationDraft(key, ca, cb, relation, qa, qb, "uma frase")


def test_same_author_books_are_never_paired() -> None:
    a, b, graph, sides = _one_pair([_claim(1, 57628)], [_claim(2, 57634)],
                                   a_book=57628, b_book=57634)
    judge = Judge()
    relate = _relate(graph, Store(sides, overlap=[(57628, 57634)]), judge)
    assert relate.candidates(57628, 0.65) == []
    assert relate(57628)["candidates"] == 0
    assert judge.calls == []


def test_pair_without_shared_concept_is_not_sent() -> None:
    _, _, graph, sides = _one_pair([_claim(1, 11, concepts=(1,))],
                                   [_claim(2, 2680, concepts=(2,))])
    judge = Judge()
    assert _relate(graph, Store(sides), judge)(11)["candidates"] == 0
    assert judge.calls == []


def test_candidates_are_oriented_by_the_lower_book() -> None:
    a, b, _, sides = _one_pair([_claim(1, 11)], [_claim(2, 2680)])
    # read from the higher book: the edge comes back with that book first
    graph = Graph([Echo("2680:1.p1", "11:1.p1", 0.8)])
    pairs = _relate(graph, Store(sides), Judge()).candidates(2680, 0.65)
    assert [p.key for p in pairs] == ["11:1.p1|2680:1.p1"]
    assert pairs[0].shared_concepts == ("C1",)


def test_judge_sides_are_checked_per_claim() -> None:
    a, b, graph, sides = _one_pair([_claim(1, 11), _claim(3, 11)],
                                   [_claim(2, 2680)])
    key = "11:1.p1|2680:1.p1"
    qa, qb = "follows reason alone", "every choice follows"
    drafts = (
        _draft(key, 2, 1, qb, qa, "answers"),   # swapped order, quotes per side: kept
        _draft(key, 1, 3, qa, qa),              # both on side a: rejected
        _draft(key, 1, 99, qa, qb),             # 99 not in the pair: rejected
        _draft(key, 1, 2, qb, qb),              # quote_a only in b's text: rejected
    )
    store = Store(sides)
    out = _relate(graph, store, Judge(lambda pairs: [PairJudgement(key, drafts)]))(11)
    assert out["relations"] == 1 and out["relations_rejected"] == 3
    assert out["anchor_rate"] == pytest.approx(0.25)
    (saved_key, kept), = store.saved
    assert saved_key == key and [(r.claim_a, r.claim_b) for r in kept] == [(2, 1)]


def test_unshared_concept_relation_is_rejected() -> None:
    a, b, graph, sides = _one_pair(
        [_claim(1, 11, concepts=(1,)), _claim(3, 11, concepts=(9,))],
        [_claim(2, 2680, concepts=(1,))])
    key = "11:1.p1|2680:1.p1"
    drafts = (_draft(key, 3, 2, "follows reason alone", "every choice follows"),)
    store = Store(sides)
    out = _relate(graph, store, Judge(lambda pairs: [PairJudgement(key, drafts)]))(11)
    assert out["relations"] == 0 and out["relations_rejected"] == 1
    assert store.saved == [(key, [])]


def test_unknown_relation_is_rejected() -> None:
    a, b, graph, sides = _one_pair([_claim(1, 11)], [_claim(2, 2680)])
    key = "11:1.p1|2680:1.p1"
    drafts = (_draft(key, 1, 2, "follows reason alone", "every choice follows",
                     "contradicts"),)
    out = _relate(graph, Store(sides),
                  Judge(lambda pairs: [PairJudgement(key, drafts)]))(11)
    assert out["relations"] == 0 and out["relations_rejected"] == 1


def test_reannotated_fragment_is_judged_again() -> None:
    a, b, graph, sides = _one_pair([_claim(1, 11)], [_claim(2, 2680)])
    key = "11:1.p1|2680:1.p1"
    judge = Judge()
    out = _relate(graph, Store(sides, done={key: "old fingerprint"}), judge)(11)
    assert judge.calls == [[key]] and out["judged"] == 1

    judge = Judge()
    current = claims_fingerprint(a, b)
    out = _relate(graph, Store(sides, done={key: current}), judge)(11)
    assert judge.calls == [] and out["skipped"] == 1

    judge = Judge()
    _relate(graph, Store(sides, done={key: current}), judge)(11, force=True)
    assert judge.calls == [[key]]


def test_no_relation_is_an_answer() -> None:
    _, _, graph, sides = _one_pair([_claim(1, 11)], [_claim(2, 2680)])
    store, judge = Store(sides), Judge()
    out = _relate(graph, store, judge)(11)
    assert store.saved == [("11:1.p1|2680:1.p1", [])]
    assert out["judged"] == 1 and out["relations"] == 0 and out["failed"] == 0
    _relate(graph, store, judge)(11)
    assert len(judge.calls) == 1


def test_missing_pair_is_marked_failed() -> None:
    _, _, graph, sides = _one_pair([_claim(1, 11)], [_claim(2, 2680)])
    store = Store(sides)
    out = _relate(graph, store, Judge(lambda pairs: [PairJudgement("x|y", ())]))(11)
    assert store.failed == [("11:1.p1|2680:1.p1", "no judgement returned")]
    assert out["failed"] == 1 and store.finished == [("partial", None)]


def _many_pairs(n: int):
    sides, edges = {}, []
    a_claim = _claim(1, 11)
    sides[(11, "1.p1")] = _side(11, TEXT_A, a_claim)
    for i in range(n):
        path = f"1.p{i}"
        sides[(2680, path)] = _side(2680, TEXT_B, _claim(100 + i, 2680, path), path=path)
        edges.append(Echo("11:1.p1", f"2680:{path}", 0.7))
    return Graph(edges), sides


def test_three_failed_batches_stop_the_book() -> None:
    graph, sides = _many_pairs(6)
    store = Store(sides)
    judge = Judge(raises=RuntimeError("bad reply"))
    relate = RelateBook(echoes=graph, store=store, judge=judge, min_echo=0.65,
                        batch_max=1, batch_words=2400)
    with pytest.raises(AnnotatorUnavailable):
        relate(11)
    assert len(judge.calls) == 3 and len(store.failed) == 3
    assert store.finished[-1][0] == "failed"


def test_quota_stops_at_once() -> None:
    graph, sides = _many_pairs(3)
    store = Store(sides)
    judge = Judge(raises=AnnotatorUnavailable("quota"))
    with pytest.raises(AnnotatorUnavailable):
        _relate(graph, store, judge)(11)
    assert store.failed == [] and store.finished == [("failed", "quota")]


def test_batches_respect_count_and_words() -> None:
    graph, sides = _many_pairs(5)
    judge = Judge()
    _relate(graph, Store(sides), judge)(11)
    assert [len(c) for c in judge.calls] == [4, 1]

    judge = Judge()
    words = len(TEXT_A.split()) + len(TEXT_B.split())
    RelateBook(echoes=graph, store=Store(sides), judge=judge, min_echo=0.65,
               batch_max=4, batch_words=2 * words)(11)
    assert [len(c) for c in judge.calls] == [2, 2, 1]


def test_low_echo_and_missing_fragment_are_dropped() -> None:
    a, b, _, sides = _one_pair([_claim(1, 11)], [_claim(2, 2680)])
    graph = Graph([Echo("11:1.p1", "2680:1.p1", 0.60),
                   Echo("11:1.p1", "2680:9.p9", 0.90)])
    assert _relate(graph, Store(sides), Judge()).candidates(11, 0.65) == []


def _held(id: int, book_id: int, speaker: str, name: str = "") -> ClaimRef:
    claim = _claim(id, book_id)
    return ClaimRef(**{**claim.__dict__, "speaker": speaker, "speaker_name": name})


def test_same_thinker_on_both_sides_is_rejected() -> None:
    # Book 2680 quotes the author of book 11: that is not a debate.
    a = Side(11, "1.p1", TEXT_A, "", ("Doe, Jane",), (_held(1, 11, "author", "Doe"),))
    b = Side(2680, "1.p1", TEXT_B, "", ("Roe, Max",),
             (_held(2, 2680, "quoted", "Doe"), _held(3, 2680, "author", "Roe")))
    graph = Graph([Echo("11:1.p1", "2680:1.p1", 0.7)])
    key = "11:1.p1|2680:1.p1"
    drafts = (_draft(key, 1, 2, "follows reason alone", "every choice follows"),
              _draft(key, 1, 3, "follows reason alone", "every choice follows"))
    store = Store({(11, "1.p1"): a, (2680, "1.p1"): b})
    out = _relate(graph, store, Judge(lambda pairs: [PairJudgement(key, drafts)]))(11)
    assert out["relations"] == 1 and out["relations_rejected"] == 1
    assert [(r.claim_a, r.claim_b) for r in store.saved[0][1]] == [(1, 3)]
