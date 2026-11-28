"""`InheritBooks`: one ingest per book another version holds and this one lacks."""
from __future__ import annotations

import pytest

from application.growth.inherit_books import STAGES, InheritBooks
from domain.growth.inheritance import InheritedBook, UnknownVersion
from domain.jobs.job import Job, JobKind, JobState
from shared.exceptions import JobCancelled

_SOURCE = [InheritedBook(1, None), InheritedBook(2, "demand"), InheritedBook(3, "user")]


class FakeSource:
    def __init__(self, books=None, error=None) -> None:
        self._books = list(_SOURCE if books is None else books)
        self._error = error
        self.read: list[str] = []

    def exists(self, version):
        return True

    def books(self, version):
        self.read.append(version)
        if self._error is not None:
            raise self._error
        return list(self._books)


class FakeJobs:
    """Records each enqueue, which stays `queued` until a test says otherwise."""

    def __init__(self, log=None) -> None:
        self.enqueued: list[tuple] = []
        self.jobs: list[Job] = []
        self.log = log if log is not None else []

    def enqueue(self, kind, book_id, params):
        job_id = f"q{len(self.jobs) + 1}"
        self.enqueued.append((kind, book_id, params))
        self.jobs.append(Job(id=job_id, kind=kind, state=JobState.QUEUED,
                             book_id=book_id, params=params))
        self.log.append(("enqueue", kind, book_id))
        return job_id

    def list_jobs(self, limit=50, *, state=None, kind=None, book_id=None):
        found = [j for j in reversed(self.jobs)
                 if (state is None or j.state == state) and (kind is None or j.kind == kind)
                 and (book_id is None or j.book_id == book_id)]
        return found[:limit]


class FakeBooks:
    """`inherited` reads back what `record_book` wrote, with the phase in
    `phases` (a test moves a book there, as the `growth_mind` would)."""

    def __init__(self, log) -> None:
        self.recorded: list[tuple] = []
        self.log = log
        self.phases: dict[int, str] = {}

    def record_book(self, book_id, origin, gap_id, attempt_id, completed_day, mind_phase,
                    inherited_from=""):
        self.recorded.append(((book_id, origin, gap_id, attempt_id, completed_day, mind_phase),
                              {"inherited_from": inherited_from}))
        self.phases.setdefault(book_id, mind_phase)
        self.log.append(("record", book_id))

    def inherited(self, version):
        return [{"book_id": args[0], "origin": args[1], "gap_id": None, "attempt_id": None,
                 "attempt_state": None, "mind_phase": self.phases[args[0]]}
                for args, kwargs in self.recorded if kwargs["inherited_from"] == version]


class Progress:
    def __init__(self, cancel_after=None) -> None:
        self.planned = None
        self.stages: list[tuple] = []
        self.ended = 0
        self.total = None
        self.advanced = 0
        self._cancel_after = cancel_after

    def plan(self, labels): self.planned = tuple(labels)
    def begin_stage(self, label, total=None): self.stages.append((label, total))
    def set_total(self, total): self.total = total
    def detail(self, text): pass
    def note(self, text): pass
    def end_stage(self, summary=""): self.ended += 1

    def advance(self, amount=1):
        self.advanced += amount
        if self._cancel_after is not None and self.advanced >= self._cancel_after:
            raise JobCancelled("cancelled")


def _inherit(source=None, jobs=None, completed=(1,), progress=None, current="0.0.98",
             books=None):
    log: list = []
    jobs = jobs or FakeJobs(log)
    jobs.log = log
    books = books or FakeBooks(log)
    books.log = log
    use_case = InheritBooks(source or FakeSource(), jobs, books, lambda: set(completed),
                            current, progress or Progress())
    return use_case, jobs, books, log


def _ingests(jobs) -> list[tuple]:
    return [e for e in jobs.enqueued if e[0] == JobKind.INGEST]


def test_each_book_the_version_lacks_gets_one_ingest():
    use_case, jobs, _, _ = _inherit()
    result = use_case("0.0.97", job_id="j5")
    assert [book_id for _, book_id, _ in _ingests(jobs)] == [2, 3]
    assert result["books"] == 3 and result["skipped"] == 1 and result["enqueued"] == 2
    assert result["from"] == "0.0.97"


def test_a_growth_book_keeps_its_origin_without_a_day_and_skips_stage_seven():
    use_case, jobs, books, log = _inherit()
    use_case("0.0.97", job_id="j5")
    assert books.recorded == [((2, "demand", None, None, None, "pending"),
                               {"inherited_from": "0.0.97"})]
    assert log.index(("record", 2)) < log.index(("enqueue", JobKind.INGEST, 2))
    assert (JobKind.INGEST, 2, {"origin": "growth", "annotate": False,
                                "inherited_from": "0.0.97"}) in jobs.enqueued


def test_a_user_book_ingests_with_stage_seven():
    use_case, jobs, books, _ = _inherit()
    result = use_case("0.0.97", job_id="j5")
    assert (JobKind.INGEST, 3, {"inherited_from": "0.0.97"}) in jobs.enqueued
    assert all(call[0][0] != 3 for call in books.recorded)
    assert result["growth"] == 1 and result["plain"] == 1


def test_a_growth_mind_follows_the_growth_ingests():
    use_case, jobs, _, _ = _inherit()
    result = use_case("0.0.97", job_id="j5")
    assert jobs.enqueued[-1] == (JobKind.GROWTH_MIND, None,
                                 {"cycle_id": "j5", "inherited_from": "0.0.97"})
    assert result["mind_job_id"] == "q3"


def test_a_growth_mind_queued_before_the_ingests_does_not_replace_the_one_after():
    """An older queued `growth_mind` runs before the ingests just queued (FIFO):
    the inherited books need one of their own after them."""
    jobs = FakeJobs()
    jobs.enqueue(JobKind.GROWTH_MIND, None, {"cycle_id": "earlier"})
    use_case, jobs, _, _ = _inherit(jobs=jobs)
    result = use_case("0.0.97", job_id="j5")
    assert jobs.enqueued[-1] == (JobKind.GROWTH_MIND, None,
                                 {"cycle_id": "j5", "inherited_from": "0.0.97"})
    assert [e[2]["cycle_id"] for e in jobs.enqueued if e[0] == JobKind.GROWTH_MIND] == [
        "earlier", "j5"]
    assert result["mind_job_id"] == "q4"


def test_no_growth_book_no_growth_mind():
    source = FakeSource([InheritedBook(1, None), InheritedBook(3, "user")])
    use_case, jobs, books, _ = _inherit(source=source, completed=())
    result = use_case("0.0.97", job_id="j5")
    assert all(e[0] != JobKind.GROWTH_MIND for e in jobs.enqueued)
    assert "mind_job_id" not in result and books.recorded == []
    assert result["enqueued"] == 2 and result["growth"] == 0


def _finish(jobs, books) -> None:
    """Every queued job completed, every inherited book projected."""
    for job in jobs.jobs:
        job.state = JobState.COMPLETED
    for book_id in books.phases:
        books.phases[book_id] = "projected"


def test_running_twice_after_everything_is_projected_enqueues_nothing_new():
    use_case, jobs, books, _ = _inherit()
    use_case("0.0.97", job_id="j5")
    _finish(jobs, books)
    first = list(jobs.enqueued)
    result = _inherit(jobs=jobs, books=books, completed=(1, 2, 3))[0]("0.0.97", job_id="j6")
    assert jobs.enqueued == first and len(books.recorded) == 1
    assert result["enqueued"] == 0 and result["skipped"] == 3
    assert "mind_job_id" not in result


def test_a_rerun_while_a_growth_ingest_is_still_queued_queues_a_fresh_mind():
    use_case, jobs, _, _ = _inherit()
    use_case("0.0.97", job_id="j5")
    first = len(jobs.enqueued)
    result = use_case("0.0.97", job_id="j6")
    assert result["enqueued"] == 0
    assert jobs.enqueued[first:] == [(JobKind.GROWTH_MIND, None,
                                      {"cycle_id": "j6", "inherited_from": "0.0.97"})]
    assert result["mind_job_id"] == jobs.jobs[-1].id


def test_a_rerun_with_an_inherited_book_not_projected_queues_a_fresh_mind():
    """The ingest completed, but the `growth_mind` that would move the book
    never got there (cancelled, failed): the rerun queues it one."""
    use_case, jobs, books, _ = _inherit()
    use_case("0.0.97", job_id="j5")
    _finish(jobs, books)
    books.phases[2] = "annotated"
    result = _inherit(jobs=jobs, books=books, completed=(1, 2, 3))[0]("0.0.97", job_id="j6")
    assert result["enqueued"] == 0
    assert jobs.enqueued[-1] == (JobKind.GROWTH_MIND, None,
                                 {"cycle_id": "j6", "inherited_from": "0.0.97"})


def test_a_cancelled_run_relaunched_queues_the_mind():
    """Cancelled after its growth book was queued: no mind then; the
    relaunch, with no growth book left to queue, queues it."""
    use_case, jobs, books, _ = _inherit(progress=Progress(cancel_after=1))
    with pytest.raises(JobCancelled):
        use_case("0.0.97", job_id="j5")
    assert all(e[0] != JobKind.GROWTH_MIND for e in jobs.enqueued)
    jobs.jobs[0].state = JobState.COMPLETED           # book 2's ingest ran
    relaunch, _, _, _ = _inherit(jobs=jobs, books=books, completed=(1, 2))
    result = relaunch("0.0.97", job_id="j6")
    assert [book_id for _, book_id, _ in _ingests(jobs)] == [2, 3]
    assert jobs.enqueued[-1] == (JobKind.GROWTH_MIND, None,
                                 {"cycle_id": "j6", "inherited_from": "0.0.97"})
    assert result["growth"] == 0 and result["mind_job_id"] == jobs.jobs[-1].id


def test_a_running_ingest_is_also_skipped():
    jobs = FakeJobs()
    jobs.enqueue(JobKind.INGEST, 2, {})
    jobs.jobs[0].state = JobState.RUNNING
    use_case, jobs, _, _ = _inherit(jobs=jobs)
    result = use_case("0.0.97", job_id="j5")
    assert [book_id for _, book_id, _ in _ingests(jobs)] == [2, 3]
    assert result["skipped"] == 2 and result["enqueued"] == 1


def test_inheriting_from_the_current_version_is_refused():
    source = FakeSource()
    use_case, jobs, _, _ = _inherit(source=source, current="0.0.98")
    with pytest.raises(ValueError, match="cannot inherit from the version this process serves"):
        use_case("0.0.98", job_id="j5")
    assert source.read == [] and jobs.enqueued == []


def test_an_unknown_version_fails_the_job():
    source = FakeSource(error=UnknownVersion("no database for acervo 0.0.42"))
    use_case, jobs, books, _ = _inherit(source=source)
    with pytest.raises(UnknownVersion, match="no database for acervo 0.0.42"):
        use_case("0.0.42", job_id="j5")
    assert jobs.enqueued == [] and books.recorded == []


def test_the_job_owns_one_stage():
    progress = Progress()
    use_case, jobs, _, _ = _inherit(progress=progress)
    use_case("0.0.97", job_id="j5")
    assert STAGES == ("1/1 inherit books",)
    assert progress.planned == ("1/1 inherit books",)
    assert [label for label, _ in progress.stages] == ["1/1 inherit books"]
    assert progress.ended == 1
    assert progress.total == len(_ingests(jobs)) == progress.advanced == 2


def test_a_cancellation_stops_the_loop_and_keeps_what_was_queued():
    progress = Progress(cancel_after=1)
    use_case, jobs, _, _ = _inherit(progress=progress)
    with pytest.raises(JobCancelled):
        use_case("0.0.97", job_id="j5")
    assert [book_id for _, book_id, _ in _ingests(jobs)] == [2]
    assert all(e[0] != JobKind.GROWTH_MIND for e in jobs.enqueued)
    assert progress.ended == 1
