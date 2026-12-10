"""GrowMind: finish the books already annotated (resolve, relate, project),
then annotate the pending ones, inside an optional time box."""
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


def make(pending, rec=None, progress=None, ingested=None, deadline=None):
    rec = rec or Recorder()
    books = FakeBooks(pending)
    kwargs = {"progress": progress} if progress else {}
    if deadline is not None:
        kwargs["deadline"] = deadline
    in_acervo = [b for b, _ in pending] if ingested is None else list(ingested)
    mind = GrowMind(books, rec.annotate, rec.resolve, rec.relate, rec.project,
                    lambda: list(in_acervo), **kwargs)
    return mind, books, rec


class Clock:
    """A deadline that says time is up after `allowed` checks."""

    def __init__(self, allowed: int) -> None:
        self.allowed, self.checks = allowed, 0

    def __call__(self) -> bool:
        self.checks += 1
        return self.checks > self.allowed


def test_the_stage_labels():
    assert STAGES == ("1/4 resolve concepts", "2/4 relate", "3/4 project mind", "4/4 annotate")


def test_the_books_near_the_end_are_finished_before_any_is_annotated():
    """12 came in annotated and 13 related: they are resolved, related and
    projected first; 11 is annotated last and finished by the next run."""
    mind, books, rec = make([(11, "pending"), (12, "annotated"), (13, "related")])
    result = mind()
    assert rec.calls == [("resolve",), ("relate", 12), ("project",), ("annotate", 11)]
    assert books.phases == [(12, "related"), (12, "projected"), (13, "projected"),
                            (11, "annotated")]
    assert result["books"] == [11, 12, 13]
    assert result["annotated"] == [12]              # what the relate step read
    assert result["related"] == [12, 13]            # what the project step read
    assert result["projected"] == [12, 13]
    assert result["failed"] == {}
    assert "time_box" not in result


def test_a_run_with_only_pending_books_annotates_them_and_stops_there():
    mind, books, rec = make([(11, "pending"), (12, "pending")])
    result = mind()
    assert rec.calls == [("annotate", 11), ("annotate", 12)]
    assert books.phases == [(11, "annotated"), (12, "annotated")]
    assert result["projected"] == []


def test_the_pending_books_are_annotated_in_the_order_mind_pending_gives():
    mind, _, rec = make([(30, "pending"), (10, "pending"), (20, "pending")])
    mind()
    assert rec.calls == [("annotate", 30), ("annotate", 10), ("annotate", 20)]


def test_the_result_names_only_the_phases_this_run_moved():
    """`moved` is what the diary reads: 12 came in annotated, so it moved to
    related and projected, never to annotated; 13 failed and moved nowhere."""
    rec = Recorder()
    rec.annotate_raises[13] = RuntimeError("boom")
    mind, books, _ = make([(11, "pending"), (12, "annotated"), (13, "pending")], rec)
    result = mind()
    assert result["moved"] == {"annotated": [11], "related": [12], "projected": [12]}
    moved = [(b, p) for p, ids in result["moved"].items() for b in ids]
    assert sorted(moved) == sorted(books.phases)


def test_a_run_that_moves_nothing_reports_empty_lists():
    rec = Recorder()
    rec.project_raises = RuntimeError("neo4j down")
    mind, _, _ = make([(11, "related")], rec)
    assert mind()["moved"] == {"annotated": [], "related": [], "projected": []}


def test_resolve_and_project_run_once_per_batch():
    mind, _, rec = make([(1, "annotated"), (2, "annotated"), (3, "annotated")])
    mind()
    assert rec.calls.count(("resolve",)) == 1
    assert rec.calls.count(("project",)) == 1


def test_nothing_annotated_resolves_nothing():
    mind, _, rec = make([(11, "related")])
    mind()
    assert ("resolve",) not in rec.calls


def test_a_book_with_failed_fragments_stays_pending():
    rec = Recorder()
    rec.annotate_result = {"failed": 2}
    mind, books, _ = make([(11, "pending")], rec)
    result = mind()
    assert books.phases == []
    assert result["moved"]["annotated"] == []
    assert result["failed"] == {11: "2 fragments failed"}


def test_a_book_with_failed_pairs_stays_annotated_and_says_so():
    rec = Recorder()
    rec.relate_result = {"failed": 3}
    mind, books, _ = make([(11, "annotated")], rec)
    result = mind()
    assert books.phases == []
    assert result["related"] == [] and result["failed"] == {11: "3 pairs failed"}
    assert ("project",) not in rec.calls


def test_a_book_missing_from_the_acervo_is_skipped_and_reported():
    """Removed by hand after it was listed: annotating it would fail."""
    mind, books, rec = make([(11, "pending"), (12, "annotated"), (13, "pending")],
                            ingested=[13])
    result = mind()
    assert result["missing"] == [11, 12]
    assert rec.calls == [("annotate", 13)]
    assert books.phases == [(13, "annotated")]
    assert result["failed"] == {}


def test_a_book_whose_annotation_raises_is_recorded_and_the_others_continue():
    rec = Recorder()
    rec.annotate_raises[11] = RuntimeError("boom")
    mind, books, _ = make([(11, "pending"), (12, "pending")], rec)
    result = mind()
    assert result["failed"] == {11: "boom"}
    assert books.phases == [(12, "annotated")]


def test_quota_stops_the_job_and_keeps_what_was_done():
    rec = Recorder()
    rec.annotate_raises[12] = AnnotatorUnavailable("quota")
    mind, books, _ = make([(10, "annotated"), (11, "pending"), (12, "pending")], rec)
    with pytest.raises(AnnotatorUnavailable) as raised:
        mind()
    assert books.phases == [(10, "related"), (10, "projected"), (11, "annotated")]
    # The result so far rides on the exception: what was moved is reportable.
    assert raised.value.partial["moved"] == {"annotated": [11], "related": [10],
                                             "projected": [10]}


def test_quota_while_relating_stops_before_any_annotation():
    rec = Recorder()

    def relate(book_id):
        rec.calls.append(("relate", book_id))
        raise AnnotatorUnavailable("quota")

    books = FakeBooks([(10, "annotated"), (11, "pending")])
    mind = GrowMind(books, rec.annotate, rec.resolve, relate, rec.project, lambda: [10, 11])
    with pytest.raises(AnnotatorUnavailable):
        mind()
    assert ("annotate", 11) not in rec.calls and books.phases == []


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


def test_the_time_box_stops_the_annotation_between_books():
    """Time is up after the first book: the second is left pending, and the
    job ends normally with `time_box`."""
    mind, books, rec = make([(11, "pending"), (12, "pending"), (13, "pending")],
                            deadline=Clock(allowed=1))
    result = mind()
    assert rec.calls == [("annotate", 11)]
    assert books.phases == [(11, "annotated")]
    assert result["time_box"] is True


def test_the_time_box_stops_the_relation_and_skips_the_rest():
    """Time is up after relating one book: the other stays annotated, nothing
    is projected (the next run does it first) and nothing is annotated."""
    mind, books, rec = make([(11, "annotated"), (12, "annotated"), (13, "pending")],
                            deadline=Clock(allowed=1))
    result = mind()
    assert rec.calls == [("resolve",), ("relate", 11)]
    assert books.phases == [(11, "related")]
    assert result["time_box"] is True and result["projected"] == []


def test_a_book_is_never_cut_in_the_middle():
    """The deadline is read between books only: one that passes it during a
    book still finishes that book."""
    checks: list[str] = []
    rec = Recorder()

    def annotate(book_id):
        checks.append(f"annotate {book_id}")
        return {"failed": 0}

    def deadline():
        checks.append("deadline")
        return len(checks) > 2

    books = FakeBooks([(11, "pending"), (12, "pending")])
    mind = GrowMind(books, annotate, rec.resolve, rec.relate, rec.project, lambda: [11, 12],
                    deadline=deadline)
    result = mind()
    assert checks == ["deadline", "annotate 11", "deadline"]
    assert books.phases == [(11, "annotated")] and result["time_box"] is True


def test_a_time_box_that_never_runs_out_changes_nothing():
    mind, _, rec = make([(11, "annotated"), (12, "pending")], deadline=lambda: False)
    result = mind()
    assert rec.calls == [("resolve",), ("relate", 11), ("project",), ("annotate", 12)]
    assert "time_box" not in result


def test_four_stages_always_open_and_close():
    progress = FakeProgress()
    mind, _, _ = make([], progress=progress)
    result = mind()
    assert progress.events[0] == ("plan", list(STAGES))
    assert [e for e in progress.events if e[0] == "begin"] == [("begin", s) for s in STAGES]
    assert len([e for e in progress.events if e[0] == "end"]) == 4
    assert result["books"] == [] and result["missing"] == []


def test_four_stages_open_and_close_also_under_the_time_box():
    progress = FakeProgress()
    mind, _, _ = make([(11, "annotated"), (12, "annotated")], progress=progress,
                      deadline=Clock(allowed=0))
    assert mind()["time_box"] is True
    assert [e for e in progress.events if e[0] == "begin"] == [("begin", s) for s in STAGES]
    assert len([e for e in progress.events if e[0] == "end"]) == 4
