"""GrowMind: annotate, resolve, relate and project the books the growth added."""
from __future__ import annotations

import pytest

from application.growth.grow_mind import STAGES, GrowMind
from shared.exceptions import AnnotatorUnavailable, JobCancelled


class FakeBooks:
    def __init__(self, pending):
        self._pending = pending
        self.phases: list[tuple[int, str]] = []

    def mind_pending(self):
        return list(self._pending)

    def set_mind_phase(self, book_id, phase):
        self.phases.append((book_id, phase))


class Recorder:
    def __init__(self):
        self.calls: list[tuple] = []
        self.annotate_result = {"failed": 0}
        self.relate_result = {"failed": 0}
        self.annotate_raises: dict[int, Exception] = {}
        self.project_raises: Exception | None = None

    def annotate(self, book_id):
        self.calls.append(("annotate", book_id))
        if book_id in self.annotate_raises:
            raise self.annotate_raises[book_id]
        return dict(self.annotate_result)

    def resolve(self):
        self.calls.append(("resolve",))
        return {}

    def relate(self, book_id):
        self.calls.append(("relate", book_id))
        return dict(self.relate_result)

    def project(self):
        self.calls.append(("project",))
        if self.project_raises:
            raise self.project_raises
        return {}


class FakeProgress:
    def __init__(self):
        self.events: list[tuple] = []

    def plan(self, labels):
        self.events.append(("plan", list(labels)))

    def begin_stage(self, label, total=None):
        self.events.append(("begin", label))

    def end_stage(self, summary=""):
        self.events.append(("end",))

    def set_total(self, total): ...
    def advance(self, amount=1): ...
    def detail(self, text): ...
    def note(self, text): ...


def make(pending, rec=None, progress=None, ingested=None):
    rec = rec or Recorder()
    books = FakeBooks(pending)
    kwargs = {"progress": progress} if progress else {}
    in_acervo = [b for b, _ in pending] if ingested is None else list(ingested)
    mind = GrowMind(books, rec.annotate, rec.resolve, rec.relate, rec.project,
                    lambda: list(in_acervo), **kwargs)
    return mind, books, rec


def test_the_mind_runs_in_order_and_advances_each_phase():
    mind, books, rec = make([(11, "pending"), (12, "annotated")])
    result = mind()
    assert rec.calls == [("annotate", 11), ("resolve",), ("relate", 11), ("relate", 12),
                         ("project",)]
    assert books.phases == [(11, "annotated"), (11, "related"), (12, "related"),
                            (11, "projected"), (12, "projected")]
    assert result["books"] == [11, 12]
    assert result["annotated"] == [11, 12]
    assert result["related"] == [11, 12]
    assert result["projected"] == [11, 12]
    assert result["failed"] == {}


def test_the_result_names_only_the_phases_this_run_moved():
    """`moved` is what the diary reads: 12 came in annotated, so it moved to
    related and projected, never to annotated; 13 failed and moved nowhere."""
    rec = Recorder()
    rec.annotate_raises[13] = RuntimeError("boom")
    mind, books, _ = make([(11, "pending"), (12, "annotated"), (13, "pending")], rec)
    result = mind()
    assert result["moved"] == {"annotated": [11], "related": [11, 12],
                               "projected": [11, 12]}
    assert result["annotated"] == [11, 12]          # the books the relate step read
    moved = [(b, p) for p, ids in result["moved"].items() for b in ids]
    assert sorted(moved) == sorted(books.phases)


def test_a_run_that_moves_nothing_reports_empty_lists():
    rec = Recorder()
    rec.project_raises = RuntimeError("neo4j down")
    mind, _, _ = make([(11, "related")], rec)
    assert mind()["moved"] == {"annotated": [], "related": [], "projected": []}


def test_resolve_and_project_run_once_per_batch():
    mind, _, rec = make([(1, "pending"), (2, "pending"), (3, "pending")])
    mind()
    assert rec.calls.count(("resolve",)) == 1
    assert rec.calls.count(("project",)) == 1


def test_a_book_with_failed_fragments_stays_pending():
    rec = Recorder()
    rec.annotate_result = {"failed": 2}
    mind, books, _ = make([(11, "pending")], rec)
    result = mind()
    assert books.phases == []
    assert result["annotated"] == []
    assert ("resolve",) not in rec.calls
    assert ("relate", 11) not in rec.calls
    assert ("project",) not in rec.calls
    assert result["failed"] == {11: "2 fragments failed"}


def test_a_book_with_failed_pairs_stays_annotated_and_says_so():
    rec = Recorder()
    rec.relate_result = {"failed": 3}
    mind, books, _ = make([(11, "annotated")], rec)
    result = mind()
    assert books.phases == []
    assert result["related"] == [] and result["failed"] == {11: "3 pairs failed"}


def test_a_growth_book_missing_from_the_acervo_is_skipped_and_reported():
    """Removed by hand after the growth brought it in: annotating it would fail."""
    mind, books, rec = make([(11, "pending"), (12, "annotated"), (13, "pending")],
                            ingested=[13])
    result = mind()
    assert result["missing"] == [11, 12]
    assert ("annotate", 11) not in rec.calls and ("relate", 12) not in rec.calls
    assert rec.calls[0] == ("annotate", 13)
    assert all(b == 13 for b, _p in books.phases)
    assert result["failed"] == {}


def test_a_book_whose_annotation_raises_is_recorded_and_the_others_continue():
    rec = Recorder()
    rec.annotate_raises[11] = RuntimeError("boom")
    mind, books, _ = make([(11, "pending"), (12, "pending")], rec)
    result = mind()
    assert result["failed"] == {11: "boom"}
    assert (12, "annotated") in books.phases
    assert (11, "annotated") not in books.phases


def test_quota_stops_the_job_and_keeps_what_was_done():
    rec = Recorder()
    rec.annotate_raises[12] = AnnotatorUnavailable("quota")
    mind, books, _ = make([(11, "pending"), (12, "pending")], rec)
    with pytest.raises(AnnotatorUnavailable) as raised:
        mind()
    assert books.phases == [(11, "annotated")]
    # The result so far rides on the exception: what was moved is reportable.
    assert raised.value.partial["moved"] == {"annotated": [11], "related": [],
                                             "projected": []}


def test_a_cancelled_run_leaves_what_it_moved_in_the_callers_dict():
    rec = Recorder()
    rec.annotate_raises[12] = JobCancelled("stop")
    moved: dict = {}
    books = FakeBooks([(11, "pending"), (12, "pending")])
    mind = GrowMind(books, rec.annotate, rec.resolve, rec.relate, rec.project,
                    lambda: [11, 12], moved=moved)
    with pytest.raises(JobCancelled):
        mind()
    assert moved == {"annotated": [11], "related": [], "projected": []}


def test_a_graph_outage_leaves_books_related():
    rec = Recorder()
    rec.project_raises = RuntimeError("neo4j down")
    mind, books, _ = make([(11, "annotated")], rec)
    result = mind()
    assert result["project"].startswith("failed:")
    assert books.phases == [(11, "related")]
    assert result["projected"] == []


def test_a_related_book_is_only_projected():
    mind, books, rec = make([(11, "related")])
    result = mind()
    assert rec.calls == [("project",)]
    assert books.phases == [(11, "projected")]
    assert result["projected"] == [11]


def test_four_stages_always_open_and_close():
    progress = FakeProgress()
    mind, _, _ = make([], progress=progress)
    result = mind()
    assert progress.events[0] == ("plan", list(STAGES))
    assert [e for e in progress.events if e[0] == "begin"] == [("begin", s) for s in STAGES]
    assert len([e for e in progress.events if e[0] == "end"]) == 4
    assert len(STAGES) == 4
    assert result["books"] == [] and result["missing"] == []
