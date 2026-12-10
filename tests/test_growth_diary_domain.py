"""The growth diary: what each cycle stage's result says happened."""
from domain.growth.diary import (
    EVENT_KINDS, GrowthEvent, followup_events, launch_events, mind_events, stage_events,
)


def test_grouping_opens_and_reopens_gaps():
    assert stage_events("gaps", {"assigned": 1, "created": 1, "opened": [4], "reopened": [2]}) == [
        GrowthEvent("gap_opened", gap_id=4), GrowthEvent("gap_reopened", gap_id=2, data={"by": "question"})]


def test_diagnosis_is_an_event_per_gap():
    assert stage_events("diagnose", {"diagnoses": [[4, "missing"]]}) == [
        GrowthEvent("gap_diagnosed", gap_id=4, data={"diagnosis": "missing"})]


def test_a_measured_tune_is_accepted_or_rejected_with_its_measures():
    tune = {"measured": True, "accepted": False, "version": 3, "net_wins": 1, "covered_gaps": [4]}
    [event] = stage_events("tune", {"ran": True, "tune": tune, "closed": [], "stuck": []})
    assert event.kind == "tune_rejected" and event.data["version"] == 3 and event.data["net_wins"] == 1


def test_an_unmeasured_tune_writes_no_tune_event():
    assert stage_events("tune", {"ran": True, "tune": {"measured": False}, "closed": [], "stuck": []}) == []


def test_the_concept_route_and_the_tune_settle_are_events():
    out = stage_events("tune", {"tune": {}, "concepts": {"reached": [5], "resolve_job_id": "j3"},
                                "closed": [6], "stuck": [7]})
    assert [(e.kind, e.gap_id) for e in out] == [("concept_route", 5), ("gap_closed", 6), ("gap_stuck", 7)]


def test_any_stage_out_of_budget_says_so():
    assert stage_events("judge", {"judged": 3, "budget_exhausted": True}) == [
        GrowthEvent("budget_exhausted", data={"stage": "judge"})]


def test_a_skipped_stage_writes_nothing():
    assert stage_events("tune", {"ran": False, "reason": "no gap to tune"}) == []


def test_the_grow_stage_reports_the_gaps_its_recheck_closed():
    assert stage_events("grow", {"closed": [3]}) == [GrowthEvent("gap_closed", gap_id=3, data={"by": "grow"})]


def test_an_unknown_stage_or_an_empty_result_writes_nothing():
    assert stage_events("nothing", {}) == []
    assert stage_events("grow", {}) == []


def test_close_writes_closures_and_proposals():
    out = stage_events("close", {"closed": [4], "improvements": {
        "written": [{"id": 9, "gap_id": 5, "book_id": None, "kind": "retrieval", "drafted": False}],
        "drafted": [{"id": 8, "gap_id": None, "book_id": 77, "kind": "parsing", "drafted": True}]}})
    assert [(e.kind, e.gap_id, e.book_id) for e in out] == [
        ("gap_closed", 4, None), ("improvement_written", 5, None), ("improvement_drafted", None, 77)]


def test_a_completed_followup_finishes_the_ingest_and_may_close_or_stick():
    out = followup_events({"attempt": 3, "book_id": 11, "gap_id": 4, "ingest": "completed",
                           "skipped": False, "check": {"outcome": "open"}, "gap": "stuck"})
    assert [e.kind for e in out] == ["ingest_finished", "gap_stuck"] and out[0].book_id == 11


def test_a_followup_whose_check_closed_the_gap_says_so():
    out = followup_events({"attempt": 3, "book_id": 11, "gap_id": 4, "ingest": "completed",
                           "check": {"outcome": "closed"}})
    assert [(e.kind, e.data.get("by")) for e in out] == [("ingest_finished", None), ("gap_closed", "book")]
    assert out[1].data["attempt_id"] == 3


def test_a_waiting_followup_writes_nothing():
    assert followup_events({"waiting": True, "followup_job_id": "j2"}) == []


def test_mind_phases_are_one_event_per_book_and_phase():
    out = mind_events({"annotated": [11], "related": [11], "projected": []})
    assert [(e.kind, e.book_id, e.data["phase"]) for e in out] == [
        ("mind_phase", 11, "annotated"), ("mind_phase", 11, "related")]


def test_a_run_that_moved_no_book_writes_no_mind_event():
    assert mind_events({}) == []
    assert mind_events({"annotated": [], "related": [], "projected": []}) == []


def test_a_launch_chooses_the_book_and_launches_its_ingest():
    out = launch_events(3, 77, 4, "demand", "fits", "A Treatise", "j1", "j2")
    assert [(e.kind, e.gap_id, e.book_id) for e in out] == [
        ("book_chosen", 4, 77), ("ingest_launched", 4, 77)]
    assert out[0].data == {"attempt_id": 3, "origin": "demand", "reason": "fits", "title": "A Treatise"}
    assert out[1].data == {"attempt_id": 3, "ingest_job_id": "j1", "followup_job_id": "j2"}


def test_every_event_kind_is_in_the_vocabulary():
    assert {"gap_opened", "book_chosen", "tune_rejected", "improvement_written", "mind_phase"} <= set(EVENT_KINDS)
