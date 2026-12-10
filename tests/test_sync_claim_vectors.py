"""`SyncClaimVectors`: one point per claim, only the missing ones encoded."""
from __future__ import annotations

import pytest

from application.growth.sync_claim_vectors import SyncClaimVectors
from shared.exceptions import JobCancelled, ZeroDenseVector


class FakeSource:
    def __init__(self, rows):
        self.rows = sorted(rows)
        self.pages: list = []

    def ids(self):
        return {row[0] for row in self.rows}

    def claims_by_ids(self, ids):
        self.pages.append(sorted(ids))
        wanted = set(ids)
        return [row for row in self.rows if row[0] in wanted]


class FakeIndex:
    def __init__(self, ids=()):
        self.points = {i: None for i in ids}
        self.ensured = 0
        self.upserts: list = []
        self.deleted: list = []

    def ensure(self):
        self.ensured += 1

    def ids(self):
        return set(self.points)

    def upsert(self, points):
        self.upserts.append([p[0] for p in points])
        for claim_id, book_id, path, dense in points:
            self.points[claim_id] = (book_id, path, dense)

    def delete(self, ids):
        self.deleted.append(sorted(ids))
        for i in ids:
            self.points.pop(i, None)


class FakeEmbedder:
    def __init__(self, zero_for=()):
        self.texts: list = []
        self.zero_for = set(zero_for)

    def encode_documents(self, texts):
        self.texts.append(list(texts))
        dense = [[0.0, 0.0] if t in self.zero_for else [1.0, float(len(t))]
                 for t in texts]
        return dense, [{} for _ in texts]


class Progress:
    def __init__(self, cancel_after=None):
        self.total = None
        self.done = 0
        self.cancel_after = cancel_after
        self.stages: list = []

    def set_total(self, total):
        self.total = total

    def advance(self, amount=1):
        self.done += amount
        if self.cancel_after is not None and self.done >= self.cancel_after:
            raise JobCancelled("cancel")

    def begin_stage(self, *a, **k):
        self.stages.append(a)

    def end_stage(self, *a, **k):
        self.stages.append(a)

    def detail(self, text):
        return None


def _rows(n, start=1):
    return [(i, 10 + i % 2, f"1.p{i}", f"claim {i}") for i in range(start, start + n)]


def test_first_sync_encodes_every_claim_in_batches():
    source, index, embedder = FakeSource(_rows(5)), FakeIndex(), FakeEmbedder()
    progress = Progress()
    result = SyncClaimVectors(source, index, embedder, progress, batch=2)()
    assert result == {"added": 5, "removed": 0, "total": 5}
    assert index.ensured == 1
    assert embedder.texts == [["claim 1", "claim 2"], ["claim 3", "claim 4"], ["claim 5"]]
    assert source.pages == [[1, 2], [3, 4], [5]]  # texts fetched one batch at a time
    assert index.upserts == [[1, 2], [3, 4], [5]]
    assert index.points[3] == (11, "1.p3", [1.0, 7.0])
    assert (progress.total, progress.done) == (5, 5)
    assert progress.stages == []                 # it never opens a stage


def test_second_sync_only_encodes_new_claims_and_removes_gone_ones():
    source = FakeSource(_rows(3, start=2) + _rows(1, start=9))   # 2,3,4 and 9
    index = FakeIndex(ids=[1, 2, 3, 4])                           # 1 was re-annotated away
    embedder = FakeEmbedder()
    result = SyncClaimVectors(source, index, embedder, batch=64)()
    assert result == {"added": 1, "removed": 1, "total": 4}
    assert embedder.texts == [["claim 9"]]
    assert source.pages == [[9]]                 # only the missing claim's text is read
    assert index.deleted == [[1]]
    assert set(index.points) == {2, 3, 4, 9}


def test_nothing_to_do_encodes_nothing():
    source, index, embedder = FakeSource(_rows(2)), FakeIndex(ids=[1, 2]), FakeEmbedder()
    progress = Progress()
    assert SyncClaimVectors(source, index, embedder, progress)() == {
        "added": 0, "removed": 0, "total": 2}
    assert embedder.texts == [] and index.upserts == [] and index.deleted == []
    assert source.pages == []
    assert progress.total == 0


def test_a_zero_vector_is_refused_before_its_batch_is_written():
    source = FakeSource(_rows(3))
    index = FakeIndex()
    embedder = FakeEmbedder(zero_for={"claim 3"})
    with pytest.raises(ZeroDenseVector, match="claim 3"):
        SyncClaimVectors(source, index, embedder, batch=2)()
    assert index.upserts == [[1, 2]]


def test_cancel_propagates_and_keeps_what_was_written():
    source, index, embedder = FakeSource(_rows(5)), FakeIndex(), FakeEmbedder()
    with pytest.raises(JobCancelled):
        SyncClaimVectors(source, index, embedder, Progress(cancel_after=2), batch=2)()
    assert index.upserts == [[1, 2]]
    # The next run resumes from what is stored.
    result = SyncClaimVectors(source, index, FakeEmbedder(), batch=2)()
    assert result == {"added": 3, "removed": 0, "total": 5}
