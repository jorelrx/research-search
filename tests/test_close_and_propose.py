"""`CloseAndPropose`: stage 7 — the gaps an accepted search configuration
covered are rerun, then the proposals are written and drafted.

The judge spends before the writer: the reruns come first, the rows are always
written (no LLM), and the drafts get what budget is left. A broken rerun
leaves the gap untouched; quota in a rerun stops the job; quota in the drafts
ends the stage with what was drafted and `unavailable`.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime

import pytest

from application.growth.close_and_propose import CloseAndPropose
from domain.growth.gaps import GapSummary
from domain.growth.improvements import Improvement
from shared.contracts.progress import NullProgress
from shared.exceptions import AnnotatorUnavailable, JobCancelled

class FakeBudget:
    """Only `remaining` is read here: the checks and the drafts spend it."""

    def __init__(self, remaining: int = 10):
        self.left = remaining

    def remaining(self) -> int:
        return self.left


JUDGE, WRITER, BUDGET = object(), object(), FakeBudget()
T0 = datetime(2026, 11, 28)
# The active search configuration's version in these tests.
V = 12
ACCEPTED = {"ran": True, "captured": True, "measured": True, "accepted": True,
            "version": V, "covered_gaps": [4, 5, 6]}


def gap(gap_id: int, state: str = "open", rechecked_config: int | None = None) -> GapSummary:
    return GapSummary(gap_id, "demand", state, "misranked", f"gap {gap_id}", 1, False, T0,
                      0, 1, rechecked_config, True)


class FakeGaps:
    """`measured` filters by state, as `GapRepository.measured` does."""

    def __init__(self, gaps):
        self.rows = {g.id: g for g in gaps}
        self.states: list[tuple] = []
        self.rechecked: list[tuple] = []
        self.measured_calls: list[tuple] = []

    def measured(self, states):
        self.measured_calls.append(states)
        return [g for g in self.rows.values() if g.state in states]

    def set_state(self, gap_id, state):
        self.states.append((gap_id, state))

    def set_rechecked(self, gap_id, version):
        self.rechecked.append((gap_id, version))


class FakeActive:
    def __init__(self, version=V):
        self.version = version

    def current(self):
        return None, self.version


class FakeCheck:
    """Scripted per gap: an outcome, a result dict, or an exception."""

    def __init__(self, order, script=None):
        self.order = order
        self.script = dict(script or {})
        self.calls: list[tuple] = []

    def __call__(self, gap_id, judge, budget, attempt_id):
        self.calls.append((gap_id, judge, budget, attempt_id))
        self.order.append(f"check {gap_id}")
        step = self.script.get(gap_id, "open")
        if isinstance(step, Exception):
            raise step
        if isinstance(step, dict):
            return dict(step)
        return {"outcome": step, "served": 0, "total": 1, "judged": 1}


@dataclass
class FakePropose:
    order: list
    written: list = field(default_factory=list)
    drafted: object = None
    progress: object = None
    draft_calls: list = field(default_factory=list)
    progresses: list = field(default_factory=list)

    def collect(self):
        self.order.append("collect")
        self.progresses.append(self.progress)
        return list(self.written)

    def draft(self, writer, budget):
        self.order.append("draft")
        self.progresses.append(self.progress)
        self.draft_calls.append((writer, budget))
        if isinstance(self.drafted, Exception):
            raise self.drafted
        return dict(self.drafted or {"drafted": [], "failed": 0})


class World:
    def __init__(self, gaps=(), script=None, written=(), drafted=None, version=V):
        self.order: list[str] = []
        self.gaps = FakeGaps(gaps)
        self.check = FakeCheck(self.order, script)
        self.propose = FakePropose(self.order, list(written), drafted)
        self.active = FakeActive(version)

    def __call__(self, tune=ACCEPTED, progress=None, budget=BUDGET) -> dict:
        kwargs = {"progress": progress} if progress is not None else {}
        use_case = CloseAndPropose(self.gaps, self.check, self.propose, self.active, **kwargs)
        return use_case(JUDGE, WRITER, budget, tune)


def imp(imp_id: int, gap_id: int | None = None, book_id: int | None = None,
        kind: str = "retrieval", drafted: bool = False) -> Improvement:
    return Improvement(kind, f"title {imp_id}", {}, gap_id=gap_id, book_id=book_id,
                       drafted=drafted, id=imp_id)


def test_an_accepted_tune_reruns_the_covered_open_gaps():
    # 6 was closed by the tune stage; 7 is open but the tune did not cover it.
    w = World([gap(4), gap(5, state="diagnosed"), gap(6, state="closed"), gap(7)])
    out = w()
    assert w.gaps.measured_calls == [("open", "diagnosed")]
    assert w.check.calls == [(4, JUDGE, BUDGET, None), (5, JUDGE, BUDGET, None)]
    assert out["rechecked"] == 2


def test_a_gap_whose_rerun_passes_is_closed():
    w = World([gap(4), gap(5)], script={4: "closed"})
    out = w()
    assert out["closed"] == [4]
    assert out["deferred"] == [] and out["failed"] == 0


def test_a_broken_rerun_leaves_the_gap_untouched():
    w = World([gap(4)], script={4: "deferred"})
    out = w()
    assert out["deferred"] == [4] and out["closed"] == []
    assert w.gaps.states == [] and w.gaps.rechecked == []


def test_a_decided_rerun_records_the_active_version():
    w = World([gap(4), gap(5), gap(6)], script={4: "closed", 5: "open", 6: "deferred"})
    w()
    assert w.gaps.rechecked == [(4, V), (5, V)]


def test_a_gap_already_rechecked_under_the_active_version_is_skipped():
    # The tune stage rechecked 4 under the active version this cycle; 5 under an old one.
    w = World([gap(4, rechecked_config=V), gap(5, rechecked_config=V - 1)])
    out = w()
    assert [c[0] for c in w.check.calls] == [5]
    assert out["rechecked"] == 1


@pytest.mark.parametrize("tune", [
    {"ran": True, "captured": True, "measured": True, "accepted": False,
     "covered_gaps": [4]},
    {"ran": True, "captured": False, "measured": False, "accepted": False},
    None,
])
def test_a_rejected_or_unmeasured_tune_reruns_nothing(tune):
    w = World([gap(4)], written=[imp(9, gap_id=4)])
    out = w(tune)
    assert w.check.calls == []
    assert w.order == ["collect", "draft"]
    assert out["rechecked"] == 0 and out["closed"] == [] and out["deferred"] == []
    assert [i["id"] for i in out["improvements"]["written"]] == [9]


def test_the_judge_spends_before_the_writer():
    w = World([gap(4)])
    w()
    assert w.order == ["check 4", "collect", "draft"]
    assert w.propose.draft_calls == [(WRITER, BUDGET)]


def test_an_exhausted_budget_in_the_reruns_still_writes_the_rows_undrafted():
    exhausted = {"outcome": "deferred", "served": 0, "total": 2, "judged": 0,
                 "budget_exhausted": True}
    w = World([gap(4), gap(5)], script={4: exhausted}, written=[imp(9, gap_id=4)])
    out = w()
    assert [c[0] for c in w.check.calls] == [4]
    assert w.order == ["check 4", "collect"]
    assert out["budget_exhausted"] is True
    # Running out of budget is not a broken rerun: the gap waits, uncounted.
    assert out["deferred"] == [] and w.gaps.rechecked == []
    assert out["improvements"] == {
        "written": [{"id": 9, "gap_id": 4, "book_id": None, "kind": "retrieval",
                     "drafted": False}],
        "drafted": [], "failed": 0}


def test_a_spent_budget_skips_the_reruns_and_still_writes_the_rows():
    """No budget left before the reruns: a check would record a rerun search
    it could not judge, so none runs."""
    w = World([gap(4), gap(5)], written=[imp(9, gap_id=4)])
    out = w(budget=FakeBudget(remaining=0))
    assert w.check.calls == [] and w.gaps.measured_calls == []
    assert w.order == ["collect"]
    assert out["budget_exhausted"] is True
    assert out["rechecked"] == 0 and out["deferred"] == [] and out["closed"] == []
    assert [i["id"] for i in out["improvements"]["written"]] == [9]


def test_a_budget_that_cannot_be_read_skips_the_reruns_and_still_writes_the_rows():
    class Unreadable:
        def remaining(self):
            raise RuntimeError("ledger read failed")

    w = World([gap(4)], written=[imp(9, gap_id=4)])
    out = w(budget=Unreadable())
    assert w.check.calls == [] and w.order == ["collect"]
    assert out["budget_exhausted"] is True
    assert [i["id"] for i in out["improvements"]["written"]] == [9]


def test_a_cancelled_budget_read_stops_the_job():
    class Cancelled:
        def remaining(self):
            raise JobCancelled("stop")

    w = World([gap(4)])
    with pytest.raises(JobCancelled):
        w(budget=Cancelled())


def test_without_an_active_version_every_covered_gap_is_rerun_and_none_recorded():
    # No version to compare with: a gap rechecked before is not skipped, and
    # a decided check has no version to record.
    w = World([gap(4, rechecked_config=V), gap(5)], script={4: "closed", 5: "open"},
              version=None)
    out = w()
    assert [c[0] for c in w.check.calls] == [4, 5]
    assert out["rechecked"] == 2 and out["closed"] == [4]
    assert w.gaps.rechecked == []


def test_an_exhausted_budget_in_the_drafts_is_reported():
    drafted = imp(9, gap_id=4, drafted=True)
    w = World([gap(4)], drafted={"drafted": [drafted], "failed": 1, "budget_exhausted": True})
    out = w()
    assert out["budget_exhausted"] is True
    assert out["improvements"]["drafted"] == [
        {"id": 9, "gap_id": 4, "book_id": None, "kind": "retrieval", "drafted": True}]
    assert out["improvements"]["failed"] == 1


def test_a_budget_left_reports_no_exhaustion():
    out = World([gap(4)])()
    assert "budget_exhausted" not in out and "unavailable" not in out


def test_quota_in_a_rerun_stops_the_reruns_writes_the_rows_and_skips_the_drafts():
    """V4: the stage ends with what it did and `unavailable`; the cycle
    writes its diary and the mind, then fails the job."""
    written = imp(9, gap_id=7)
    w = World([gap(4), gap(5), gap(6)], script={4: "closed", 5: AnnotatorUnavailable("quota")},
              written=[written])
    out = w()
    assert out["unavailable"] == "quota"
    assert w.order == ["check 4", "check 5", "collect"]
    assert out["rechecked"] == 1 and out["closed"] == [4] and w.gaps.rechecked == [(4, V)]
    assert out["improvements"] == {
        "written": [{"id": 9, "gap_id": 7, "book_id": None, "kind": "retrieval",
                     "drafted": False}],
        "drafted": [], "failed": 0}
    assert "budget_exhausted" not in out


def test_a_cancelled_rerun_stops_the_job():
    w = World([gap(4)], script={4: JobCancelled("stop")})
    with pytest.raises(JobCancelled):
        w()
    assert "collect" not in w.order


def test_an_unexpected_rerun_error_moves_on():
    w = World([gap(4), gap(5)], script={4: RuntimeError("postgres went away"), 5: "closed"})
    out = w()
    assert out["failed"] == 1 and out["closed"] == [5]
    assert w.gaps.rechecked == [(5, V)]


def test_quota_in_the_drafts_ends_the_stage_with_what_was_drafted():
    drafted = imp(9, gap_id=4, drafted=True)
    quota = AnnotatorUnavailable("usage limit", partial={"drafted": [drafted], "failed": 1})
    w = World([gap(4)], script={4: "closed"}, drafted=quota)
    out = w()
    assert out["unavailable"] == "usage limit"
    assert out["closed"] == [4]
    assert out["improvements"]["drafted"] == [
        {"id": 9, "gap_id": 4, "book_id": None, "kind": "retrieval", "drafted": True}]
    assert out["improvements"]["failed"] == 1


def test_quota_in_the_drafts_without_a_partial_reports_nothing_drafted():
    w = World([gap(4)], drafted=AnnotatorUnavailable("usage limit"))
    out = w()
    assert out["unavailable"] == "usage limit"
    assert out["improvements"]["drafted"] == [] and out["improvements"]["failed"] == 0


def test_a_cancelled_draft_stops_the_job():
    w = World([gap(4)], drafted=JobCancelled("stop"))
    with pytest.raises(JobCancelled):
        w()


def test_a_cancelled_draft_carries_the_rows_written_as_the_partial():
    w = World([gap(4)], script={4: "closed"}, written=[imp(9, gap_id=7)],
              drafted=JobCancelled("stop"))
    with pytest.raises(JobCancelled) as raised:
        w()
    partial = raised.value.partial
    assert partial["closed"] == [4]
    assert [i["id"] for i in partial["improvements"]["written"]] == [9]


def test_the_proposals_report_with_the_stage_progress():
    w = World([gap(4)])
    progress = NullProgress()
    w(progress=progress)
    assert w.propose.progresses == [progress, progress]
    # The use case's own ProposeImprovements is not rebound in place.
    assert w.propose.progress is None


def test_the_result_summarises_the_proposals():
    w = World(written=[imp(9, gap_id=4), imp(10, book_id=2680, kind="parsing")])
    out = w(None)
    assert out == {
        "rechecked": 0, "closed": [], "deferred": [], "failed": 0,
        "improvements": {
            "written": [
                {"id": 9, "gap_id": 4, "book_id": None, "kind": "retrieval", "drafted": False},
                {"id": 10, "gap_id": None, "book_id": 2680, "kind": "parsing",
                 "drafted": False}],
            "drafted": [], "failed": 0}}


def test_the_reruns_report_progress():
    class Recorder(NullProgress):
        def __init__(self):
            self.calls: list = []

        def set_total(self, total):
            self.calls.append(("total", total))

        def advance(self, amount=1):
            self.calls.append(("advance", amount))

    w = World([gap(4), gap(5)])
    progress = Recorder()
    w(progress=progress)
    assert progress.calls == [("total", 2), ("advance", 1), ("advance", 1)]



def test_spent_quota_carries_the_moment_it_comes_back():
    from shared.exceptions import QuotaExhausted

    w = World([gap(4)], script={4: QuotaExhausted("spent", resets_at="2026-12-11T03:00:00Z")})
    out = w()
    assert out["quota"] is True and out["quota_resets_at"] == "2026-12-11T03:00:00Z"
    drafts = World([], drafted=QuotaExhausted("spent", resets_at="2026-12-11T04:00:00Z"))
    out = drafts(tune=None)
    assert out["quota"] is True and out["quota_resets_at"] == "2026-12-11T04:00:00Z"
    # No time said: no key.
    out = World([gap(4)], script={4: QuotaExhausted("spent")})()
    assert out["quota"] is True and "quota_resets_at" not in out
