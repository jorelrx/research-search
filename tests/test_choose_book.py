import pytest

from application.growth.budget import LlmBudget
from application.growth.choose_book import Choice, ChooseBook, Shortlist
from domain.growth.books import Candidate
from domain.growth.budget import BudgetExhausted


def row(book_id, author="Anon, A", downloads=1):
    return {"id": book_id, "title": f"t{book_id}", "authors": [{"name": author}],
            "formats": {"text/html": "x"}, "download_count": downloads}


def cand(book_id):
    return Candidate(book_id, f"t{book_id}", (), (), (), "", 0)


class FakeFinder:
    def __init__(self, rows, failing=()):
        self.rows, self.failing, self.calls = rows, set(failing), []

    def find(self, term):
        self.calls.append(term)
        if term in self.failing:
            raise RuntimeError("down")
        return self.rows.get(term, [])


class FakeBooks:
    def __init__(self, failed=(), pending=()):
        self._failed = set(failed)
        self._pending = set(pending)

    def failed_books(self):
        return set(self._failed)

    def pending_books(self):
        return set(self._pending)


class FakeLedger:
    def __init__(self):
        self.calls = []

    def llm_used(self, cycle_id):
        return len(self.calls)

    def add_llm_call(self, cycle_id, role):
        self.calls.append((cycle_id, role))


class FakeLibrarian:
    def __init__(self):
        self.chosen = []

    def terms(self, questions):
        return ["t"]

    def choose(self, questions, candidates):
        self.chosen.append(candidates)
        return candidates[0].book_id, "because"


def choose(finder, ingested=(), failed=(), pending=()):
    return ChooseBook(finder, lambda: list(ingested), FakeBooks(failed, pending))


def test_the_shortlist_excludes_ingested_failed_and_tried_books():
    finder = FakeFinder({"t": [row(1), row(2), row(3), row(4)]})
    result = choose(finder, ingested=[1], failed={2}).shortlist(["t"], {3})
    assert [c.book_id for c in result.candidates] == [4]
    assert (result.matched, result.failed_terms) == (4, 0)


def test_a_book_with_a_live_attempt_is_no_candidate():
    """Another gap's ingest of it is still on its way: a second launch would
    only be skipped, or worse, counted twice."""
    finder = FakeFinder({"t": [row(1), row(2)]})
    chooser = choose(finder, pending={1})
    assert [c.book_id for c in chooser.shortlist(["t"], set()).candidates] == [2]
    assert [c.book_id for c in chooser.remaining([cand(1), cand(2)], set())] == [2]


def test_a_term_that_fails_is_skipped():
    finder = FakeFinder({"good": [row(5)]}, failing=["bad"])
    result = choose(finder).shortlist(["bad", "good"], set())
    assert [c.book_id for c in result.candidates] == [5]
    # The failure is reported, never hidden as "no rows".
    assert (result.matched, result.failed_terms) == (1, 1)


def test_an_author_shortlist_keeps_only_that_author_and_counts_matches():
    finder = FakeFinder({"t": [row(1, "Hume, David"), row(2, "Smith, Adam")]})
    result = choose(finder, ingested=[1]).shortlist(["t"], set(), author="David Hume")
    assert result == Shortlist([], 1, 0)


def test_terms_are_capped():
    finder = FakeFinder({})
    ChooseBook(finder, lambda: [], FakeBooks(), max_terms=2).shortlist(["a", "b", "c"], set())
    assert finder.calls == ["a", "b"]


def test_one_candidate_is_chosen_without_calling_the_librarian():
    ledger, librarian = FakeLedger(), FakeLibrarian()
    c = cand(7)
    picked = choose(FakeFinder({})).pick(librarian, LlmBudget(ledger, "c", 0), ["q"], [c])
    assert picked == Choice(c, "only candidate", (c,))
    assert librarian.chosen == [] and ledger.calls == []


def test_an_empty_shortlist_picks_nothing():
    budget = LlmBudget(FakeLedger(), "c", 5)
    assert choose(FakeFinder({})).pick(FakeLibrarian(), budget, ["q"], []) is None


def test_pick_spends_one_librarian_call():
    ledger, librarian = FakeLedger(), FakeLibrarian()
    picked = choose(FakeFinder({})).pick(librarian, LlmBudget(ledger, "c", 5), ["q"],
                                         [cand(1), cand(2)])
    assert ledger.calls == [("c", "librarian")]
    assert picked.candidate.book_id == 1 and picked.reason == "because"
    assert [c.book_id for c in picked.shortlist] == [1, 2]


def test_terms_spends_one_librarian_call():
    ledger = FakeLedger()
    out = choose(FakeFinder({})).terms(FakeLibrarian(), LlmBudget(ledger, "c", 5), ["q"])
    assert out == ["t"] and ledger.calls == [("c", "librarian")]


def test_remaining_keeps_the_stored_order_minus_the_excluded():
    got = choose(FakeFinder({}), failed={11}).remaining([cand(11), cand(12), cand(13)], {13})
    assert [c.book_id for c in got] == [12]


def test_an_exhausted_budget_stops_pick():
    with pytest.raises(BudgetExhausted):
        choose(FakeFinder({})).pick(FakeLibrarian(), LlmBudget(FakeLedger(), "c", 0), ["q"],
                                    [cand(1), cand(2)])
