"""JobProgress is a ProgressReporter, so no use case learns that HTTP exists.
It writes to memory every time and to Postgres on a throttle."""
from __future__ import annotations

import pytest

from presentation.api.progress import JobProgress
from presentation.api.registry import JobRegistry
from shared.exceptions import JobCancelled


class FakeStore:
    def __init__(self, cancel: bool = False) -> None:
        self.updates: list[dict] = []
        self._cancel = cancel

    def update(self, job_id: str, **fields) -> None:
        self.updates.append(fields)

    def cancel_requested(self, job_id: str) -> bool:
        return self._cancel


def _progress(store: FakeStore, registry: JobRegistry) -> JobProgress:
    # No throttle, so every write lands and the test can count them.
    return JobProgress("j1", store, registry, throttle_seconds=0.0)


def test_plan_records_every_stage_before_the_first_opens() -> None:
    registry = JobRegistry()
    _progress(FakeStore(), registry).plan(["1/5 fetch and parse", "2/5 fragment"])
    assert registry.snapshot("j1")["stages"] == ["1/5 fetch and parse", "2/5 fragment"]


def test_begin_stage_sets_the_label_and_its_index() -> None:
    registry = JobRegistry()
    progress = _progress(FakeStore(), registry)
    progress.plan(["a", "b"])
    progress.begin_stage("b")
    snapshot = registry.snapshot("j1")
    assert snapshot["stage"] == "b"
    assert snapshot["stage_index"] == 1


def test_advance_counts_and_set_total_declares() -> None:
    registry = JobRegistry()
    progress = _progress(FakeStore(), registry)
    progress.begin_stage("a")
    progress.set_total(3)
    progress.advance()
    progress.advance()
    snapshot = registry.snapshot("j1")
    assert (snapshot["done"], snapshot["total"]) == (2, 3)


def test_begin_stage_resets_the_counter_from_the_previous_stage() -> None:
    registry = JobRegistry()
    progress = _progress(FakeStore(), registry)
    progress.begin_stage("a")
    progress.advance()
    progress.begin_stage("b")
    assert registry.snapshot("j1")["done"] == 0


def test_end_stage_clears_the_transient_detail() -> None:
    registry = JobRegistry()
    progress = _progress(FakeStore(), registry)
    progress.begin_stage("a")
    progress.detail("encoding 3.2.p11")
    progress.end_stage()
    assert registry.snapshot("j1")["detail"] == ""


def test_notes_accumulate_where_detail_replaces() -> None:
    registry = JobRegistry()
    progress = _progress(FakeStore(), registry)
    progress.note("book 2680")
    progress.note("coverage 97.1%")
    assert registry.snapshot("j1")["notes"] == ["book 2680", "coverage 97.1%"]


def test_advance_raises_when_cancellation_was_requested() -> None:
    progress = _progress(FakeStore(cancel=True), JobRegistry())
    progress.begin_stage("a")
    with pytest.raises(JobCancelled):
        progress.advance()


def test_the_throttle_holds_back_postgres_writes() -> None:
    """advance() fires once per fragment. Without a throttle that is thousands
    of UPDATEs per book, for durability nobody asked for."""
    store, registry = FakeStore(), JobRegistry()
    progress = JobProgress("j1", store, registry, throttle_seconds=3600.0)
    progress.begin_stage("a")               # a stage change always writes
    writes_after_stage = len(store.updates)
    for _ in range(100):
        progress.advance()
    assert len(store.updates) == writes_after_stage
    assert registry.snapshot("j1")["done"] == 100


def test_paused_is_a_no_op_context_manager() -> None:
    with _progress(FakeStore(), JobRegistry()).paused():
        pass


def test_subscribers_receive_every_change() -> None:
    registry = JobRegistry()
    progress = _progress(FakeStore(), registry)
    listener = registry.subscribe("j1")
    progress.note("hello")
    assert listener.get_nowait()["notes"] == ["hello"]


def test_notes_start_from_the_ones_the_job_already_has() -> None:
    """A resumed job carries `resumed after: …` in its notes; the run that
    follows appends to them instead of writing its own list over them."""
    store, registry = FakeStore(), JobRegistry()
    progress = JobProgress("j1", store, registry, throttle_seconds=0.0,
                           notes=["resumed after: quota"])
    progress.note("annotated 12 fragments")
    assert registry.snapshot("j1")["notes"] == ["resumed after: quota",
                                                "annotated 12 fragments"]
    assert store.updates[-1]["notes"] == ["resumed after: quota",
                                          "annotated 12 fragments"]
