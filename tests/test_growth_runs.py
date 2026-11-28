"""GrowthRuns: the growth cycle jobs seen from outside, with their diary."""
from __future__ import annotations

from datetime import datetime, timezone

from application.growth.runs import GrowthRuns
from domain.jobs.job import Job

T0 = datetime(2026, 11, 28, 3, 0, tzinfo=timezone.utc)


def job(job_id, kind="growth_cycle", result=None, error="", state="completed", params=None):
    return Job(id=job_id, kind=kind, state=state, result=result, error=error,
               params=params or {}, created_at=T0, started_at=T0, finished_at=T0)


class FakeJobs:
    def __init__(self, jobs):
        self.jobs = {j.id: j for j in jobs}
        self.listed: list[tuple] = []

    def list_jobs(self, limit=50, *, state=None, kind=None, book_id=None):
        self.listed.append((limit, kind))
        return [j for j in self.jobs.values() if kind is None or j.kind == kind][:limit]

    def get(self, job_id):
        return self.jobs.get(job_id)


class FakeEvents:
    def __init__(self, by_cycle=None, counts=None, by_gap=None):
        self.by_cycle = by_cycle or {}
        self._counts = counts or {}
        self.by_gap = by_gap or {}
        self.counted: list[list[str]] = []

    def for_cycle(self, cycle_job_id):
        return self.by_cycle.get(cycle_job_id, [])

    def for_gap(self, gap_id, limit=200):
        return self.by_gap.get(gap_id, [])[:limit]

    def counts(self, ids):
        self.counted.append(list(ids))
        return {i: self._counts[i] for i in ids if i in self._counts}


class FakeLedger:
    def llm_calls(self, cycle_id):
        return {"judge": 9, "writer": 1} if cycle_id == "j2" else {}


class FakeBooks:
    def __init__(self, by_cycle, by_version=None):
        self.by_cycle = by_cycle
        self.by_version = by_version or {}

    def of_cycle(self, cycle_id):
        return self.by_cycle.get(cycle_id, [])

    def inherited(self, version):
        return self.by_version.get(version, [])


EVENT = {"id": 1, "ts": T0, "kind": "gap_opened", "gap_id": 4, "book_id": None, "data": {}}
BOOK = {"book_id": 11, "origin": "demand", "gap_id": 4, "attempt_id": 2,
        "attempt_state": "pending", "mind_phase": None}


def runs(jobs, events=None, books=None):
    fake_jobs = FakeJobs(jobs)
    return GrowthRuns(fake_jobs, events or FakeEvents(), FakeLedger(),
                      books or FakeBooks({})), fake_jobs


def test_runs_are_the_growth_cycle_jobs_newest_first_with_their_event_count():
    newest = job("j2", result={"cycle": 2, "note": "n", "budget": {"used": 3}})
    older = job("j1", result={"cycle": 1})
    events = FakeEvents(counts={"j2": 5})
    reader, fake_jobs = runs([newest, older, job("j9", kind="ingest")], events)
    got = reader.list(20)
    assert [r["job_id"] for r in got] == ["j2", "j1"]
    assert fake_jobs.listed == [(20, "growth_cycle")]
    assert [r["event_count"] for r in got] == [5, 0]
    assert events.counted == [["j2", "j1"]]
    assert got[0] == {"job_id": "j2", "state": "completed", "created_at": T0,
                      "started_at": T0, "finished_at": T0, "cycle": 2, "note": "n",
                      "budget": {"used": 3}, "event_count": 5, "error": ""}


def test_a_run_carries_its_events_calls_by_role_and_books():
    reader, _ = runs([job("j2", result={"cycle": 2})],
                     FakeEvents({"j2": [EVENT]}), FakeBooks({"j2": [BOOK]}))
    got = reader.get("j2")
    assert got["events"] == [EVENT]
    assert got["llm_calls"] == {"judge": 9, "writer": 1}
    assert got["books"] == [BOOK]
    assert got["result"] == {"cycle": 2}


def test_another_kind_of_job_is_not_a_run():
    reader, _ = runs([job("j3", kind="ingest")])
    assert reader.get("j3") is None
    assert reader.get("nope") is None


def test_a_job_without_a_result_is_reported_as_such():
    reader, _ = runs([job("j4", result=None, state="running")])
    listed = reader.list(5)[0]
    assert (listed["cycle"], listed["note"], listed["budget"]) == (None, None, None)
    got = reader.get("j4")
    assert got["result"] is None and got["events"] == [] and got["books"] == []


INHERITED = {"book_id": 12, "origin": "demand", "gap_id": None, "attempt_id": None,
             "attempt_state": None, "mind_phase": "pending"}


def test_an_inherit_job_is_a_run_with_its_events_and_the_books_of_its_source():
    """Its books are recorded under the source version (`inherited_from`),
    which the job's params name, not under the job id."""
    inherit = job("i1", kind="inherit_books", result={"enqueued": 1},
                  params={"from": "0.0.97"})
    reader, _ = runs([inherit], FakeEvents({"i1": [EVENT]}),
                     FakeBooks({"i1": [BOOK]}, {"0.0.97": [INHERITED], "i1": [BOOK]}))
    got = reader.get("i1")
    assert got["events"] == [EVENT] and got["books"] == [INHERITED]
    assert got["result"] == {"enqueued": 1}


def test_a_cycle_job_never_reads_inherited_books():
    reader, _ = runs([job("j2", params={"from": "0.0.97"})],
                     books=FakeBooks({"j2": [BOOK]}, {"0.0.97": [INHERITED]}))
    assert reader.get("j2")["books"] == [BOOK]


def test_the_events_of_a_gap_come_from_the_diary():
    reader, _ = runs([], FakeEvents(by_gap={4: [EVENT]}))
    assert reader.gap_events(4) == [EVENT]
    assert reader.gap_events(5) == []
