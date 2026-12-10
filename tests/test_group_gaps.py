"""GroupGaps clusters bad searches by question embedding."""
from __future__ import annotations

import pytest

from application.growth.group_gaps import GroupGaps
from domain.growth.gaps import GapCentroid
from domain.growth.records import SearchRecord
from shared.contracts.progress import NullProgress
from shared.exceptions import JobCancelled


class FakeLog:
    def __init__(self, records):
        self.records = records

    def bad_unassigned(self):
        return self.records


class FakeEncoder:
    def __init__(self, vectors):
        self.vectors = vectors

    def dense(self, text):
        return self.vectors[text]


class FakeGaps:
    def __init__(self, existing=()):
        self.existing = list(existing)
        # Gaps whose attach reopens them (a stuck gap that traffic lands on).
        self.stuck = {g.id for g in self.existing if g.state == "stuck"}
        self.created = []
        self.attached = []
        self._next = 100

    def open_centroids(self):
        return list(self.existing)

    def create(self, search_id, label, centroid, origin="demand", state="open", diagnosis=None):
        self._next += 1
        self.created.append((self._next, search_id, label, centroid, origin, state, diagnosis))
        return self._next

    def attach(self, gap_id, search_id, centroid, size):
        self.attached.append((gap_id, search_id, centroid, size))
        return gap_id in self.stuck


def _rec(i, q):
    return SearchRecord(q, {}, [], 1, 200, "api", id=i)


def test_similar_bad_searches_share_a_gap():
    gaps = FakeGaps()
    enc = FakeEncoder({"a": [1.0, 0.0], "b": [1.0, 0.0]})
    out = GroupGaps(FakeLog([_rec(1, "a"), _rec(2, "b")]), gaps, enc)(0.8)
    assert out == {"assigned": 1, "created": 1, "opened": [101], "reopened": []}
    assert gaps.created[0][2] == "a"
    assert gaps.attached == [(gaps.created[0][0], 2, [1.0, 0.0], 2)]


def test_a_distant_search_opens_its_own_gap():
    gaps = FakeGaps()
    enc = FakeEncoder({"a": [1.0, 0.0], "b": [0.0, 1.0]})
    out = GroupGaps(FakeLog([_rec(1, "a"), _rec(2, "b")]), gaps, enc)(0.8)
    assert out == {"assigned": 0, "created": 2, "opened": [101, 102], "reopened": []}


def test_place_opens_a_gap_with_its_origin():
    gaps = FakeGaps()
    enc = FakeEncoder({"a": [1.0, 0.0]})
    out = GroupGaps(FakeLog([]), gaps, enc).place(_rec(1, "a"), 0.8, origin="invented")
    assert out == "created"
    assert gaps.created[0][4] == "invented"


def test_place_attaches_to_an_existing_gap_read_now():
    gaps = FakeGaps([GapCentroid(7, [1.0, 0.0], 1)])
    enc = FakeEncoder({"a": [1.0, 0.0]})
    out = GroupGaps(FakeLog([]), gaps, enc).place(_rec(1, "a"), 0.8)
    assert out == "assigned"
    assert gaps.attached == [(7, 1, [1.0, 0.0], 2)]


def test_an_invented_question_never_lands_on_a_stuck_gap():
    """A stuck gap reopens only for traffic (spec 6.4): the inventor's own
    guesses must not reset its book attempts."""
    gaps = FakeGaps([GapCentroid(7, [1.0, 0.0], 3, state="stuck")])
    enc = FakeEncoder({"a": [1.0, 0.0]})
    out = GroupGaps(FakeLog([]), gaps, enc).place(_rec(1, "a"), 0.8, origin="invented")
    assert out == "created"
    assert gaps.attached == []
    assert gaps.created[0][4] == "invented"


def test_an_invented_question_still_joins_an_open_gap():
    gaps = FakeGaps([GapCentroid(7, [1.0, 0.0], 3, state="stuck"),
                     GapCentroid(8, [1.0, 0.1], 1, state="diagnosed")])
    enc = FakeEncoder({"a": [1.0, 0.0]})
    out = GroupGaps(FakeLog([]), gaps, enc).place(_rec(1, "a"), 0.8, origin="invented")
    assert out == "assigned" and [a[0] for a in gaps.attached] == [8]


def test_demand_still_lands_on_a_stuck_gap():
    gaps = FakeGaps([GapCentroid(7, [1.0, 0.0], 3, state="stuck")])
    enc = FakeEncoder({"a": [1.0, 0.0]})
    out = GroupGaps(FakeLog([]), gaps, enc).place(_rec(1, "a"), 0.8)
    assert out == "assigned" and gaps.attached == [(7, 1, [1.0, 0.0], 4)]


def test_a_batch_run_creates_demand_gaps():
    gaps = FakeGaps()
    enc = FakeEncoder({"a": [1.0, 0.0]})
    GroupGaps(FakeLog([_rec(1, "a")]), gaps, enc)(0.8)
    assert gaps.created[0][4] == "demand"


def test_an_existing_gap_absorbs_and_moves_its_centroid():
    gaps = FakeGaps([GapCentroid(7, [1.0, 0.0], 3)])
    enc = FakeEncoder({"a": [0.0, 1.0]})
    out = GroupGaps(FakeLog([_rec(1, "a")]), gaps, enc)(0.0)
    assert out == {"assigned": 1, "created": 0, "opened": [], "reopened": []}
    assert gaps.attached == [(7, 1, [0.75, 0.25], 4)]


def test_grouping_reports_the_gaps_it_opened_and_reopened():
    """One record opens a gap, one lands on stuck gap 9, whose attach reopens it."""
    gaps = FakeGaps([GapCentroid(9, [0.0, 1.0], 3, state="stuck")])
    gaps._next = 0
    enc = FakeEncoder({"a": [1.0, 0.0], "b": [0.0, 1.0]})
    out = GroupGaps(FakeLog([_rec(1, "a"), _rec(2, "b")]), gaps, enc)(0.8)
    assert out["opened"] == [1] and out["reopened"] == [9]
    assert (out["assigned"], out["created"]) == (1, 1)


def test_a_cancellation_carries_the_gaps_opened_so_far():
    """The first record's gap is written; a cancellation after it rises with
    the counts so far, so the cycle's diary still gets its `gap_opened`."""

    class CancelOnAdvance(NullProgress):
        def advance(self, amount=1):
            raise JobCancelled("stop")

    gaps = FakeGaps()
    enc = FakeEncoder({"a": [1.0, 0.0], "b": [0.0, 1.0]})
    use_case = GroupGaps(FakeLog([_rec(1, "a"), _rec(2, "b")]), gaps, enc, CancelOnAdvance())
    with pytest.raises(JobCancelled) as raised:
        use_case(0.8)
    assert raised.value.partial == {"assigned": 0, "created": 1, "opened": [101],
                                    "reopened": []}
    assert len(gaps.created) == 1


def test_an_attach_to_an_open_gap_reopens_nothing():
    gaps = FakeGaps([GapCentroid(7, [1.0, 0.0], 1)])
    enc = FakeEncoder({"a": [1.0, 0.0]})
    out = GroupGaps(FakeLog([_rec(1, "a")]), gaps, enc)(0.8)
    assert out["reopened"] == [] and out["opened"] == []
