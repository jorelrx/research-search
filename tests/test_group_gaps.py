"""GroupGaps clusters bad searches by question embedding."""
from __future__ import annotations

from application.growth.group_gaps import GroupGaps
from domain.growth.gaps import GapCentroid
from domain.growth.records import SearchRecord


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
        self.created = []
        self.attached = []
        self._next = 100

    def open_centroids(self):
        return list(self.existing)

    def create(self, search_id, label, centroid):
        self._next += 1
        self.created.append((self._next, search_id, label, centroid))
        return self._next

    def attach(self, gap_id, search_id, centroid, size):
        self.attached.append((gap_id, search_id, centroid, size))


def _rec(i, q):
    return SearchRecord(q, {}, [], 1, 200, "api", id=i)


def test_similar_bad_searches_share_a_gap():
    gaps = FakeGaps()
    enc = FakeEncoder({"a": [1.0, 0.0], "b": [1.0, 0.0]})
    out = GroupGaps(FakeLog([_rec(1, "a"), _rec(2, "b")]), gaps, enc)(0.8)
    assert out == {"assigned": 1, "created": 1}
    assert gaps.created[0][2] == "a"
    assert gaps.attached == [(gaps.created[0][0], 2, [1.0, 0.0], 2)]


def test_a_distant_search_opens_its_own_gap():
    gaps = FakeGaps()
    enc = FakeEncoder({"a": [1.0, 0.0], "b": [0.0, 1.0]})
    out = GroupGaps(FakeLog([_rec(1, "a"), _rec(2, "b")]), gaps, enc)(0.8)
    assert out == {"assigned": 0, "created": 2}


def test_an_existing_gap_absorbs_and_moves_its_centroid():
    gaps = FakeGaps([GapCentroid(7, [1.0, 0.0], 3)])
    enc = FakeEncoder({"a": [0.0, 1.0]})
    out = GroupGaps(FakeLog([_rec(1, "a")]), gaps, enc)(0.0)
    assert out == {"assigned": 1, "created": 0}
    assert gaps.attached == [(7, 1, [0.75, 0.25], 4)]
