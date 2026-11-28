"""GrowthDiary: writes a stage's events under its cycle, and never fails the caller."""
from __future__ import annotations

from application.growth.diary import GrowthDiary
from domain.growth.diary import GrowthEvent, stage_events


class FakeEvents:
    def __init__(self, error: Exception | None = None):
        self.error = error
        self.added: list[tuple[str, list[GrowthEvent]]] = []

    def add(self, cycle_job_id, events):
        if self.error is not None:
            raise self.error
        self.added.append((cycle_job_id, list(events)))
        return len(events)


def test_the_diary_writes_the_events_under_the_cycle():
    store = FakeEvents()
    assert GrowthDiary(store).write("j1", [GrowthEvent("gap_opened", gap_id=4)]) == 1
    assert store.added == [("j1", [GrowthEvent("gap_opened", gap_id=4)])]


def test_no_event_no_write():
    store = FakeEvents()
    assert GrowthDiary(store).write("j1", []) == 0 and store.added == []


def test_a_failing_store_never_fails_the_caller(caplog):
    assert GrowthDiary(FakeEvents(error=RuntimeError("down"))).write(
        "j1", [GrowthEvent("gap_opened")]) == 0
    assert "not written" in caplog.text
    assert "1 events of j1" in caplog.text


def test_the_diary_translates_a_result_it_is_given_with_its_translator():
    store = FakeEvents()
    written = GrowthDiary(store).write("j1", stage_events, "gaps", {"opened": [1], "reopened": []})
    assert written == 1
    assert store.added == [("j1", [GrowthEvent("gap_opened", gap_id=1)])]


def test_a_translator_that_yields_nothing_never_touches_the_store():
    store = FakeEvents(error=RuntimeError("must not be called"))
    assert GrowthDiary(store).write("j1", stage_events, "gaps", {}) == 0


def test_a_translator_that_raises_on_a_partial_result_never_fails_the_caller(caplog):
    """A result the translator cannot read (here a `diagnoses` entry that is
    not a sequence) is no diary, never a failed stage."""
    store = FakeEvents()
    assert GrowthDiary(store).write("j1", stage_events, "diagnose", {"diagnoses": [7]}) == 0
    assert store.added == []
    assert "not translated" in caplog.text
