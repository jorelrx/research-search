from datetime import datetime

from application.growth.concept_route import ConceptRoute
from domain.annotation.concept_search import EmptyConceptQuery
from domain.growth.gaps import GapQuestion, GapSummary
from domain.growth.records import SearchRecord
from domain.jobs.job import Job


def gap(gap_id, diagnosis="misranked"):
    return GapSummary(id=gap_id, origin="demand", state="open", diagnosis=diagnosis,
                      label=f"gap {gap_id}", distinct_questions=1, has_feedback=False,
                      created_at=datetime(2026, 11, 28), book_attempts=0)


class FakeGaps:
    def __init__(self, evidence=None, questions=None):
        self._evidence = evidence or {}
        self._questions = questions or {}
        self.added = []

    def questions(self, gap_id):
        return [GapQuestion(SearchRecord(question=q, params={}, hits=[], took_ms=0, status=200), None)
                for q in self._questions.get(gap_id, ["what is x?"])]

    def evidence(self, gap_id):
        return self._evidence.get(gap_id, {"relevant": ["2:x"]})

    def add_evidence(self, gap_id, patch):
        self.added.append((gap_id, patch))


class FakeJobs:
    def __init__(self, queued=False):
        self.queued = queued
        self.enqueued = []

    def list_jobs(self, limit=50, *, state=None, kind=None, book_id=None):
        return [Job(id="q1", kind="resolve_concepts", state="queued")] if self.queued else []

    def enqueue(self, kind, book_id, params):
        self.enqueued.append((kind, book_id, params))
        return "job-1"


def route(gaps, jobs, find, positions):
    return ConceptRoute(find_concepts=find, positions=positions, gaps=gaps, jobs=jobs)


def find_9(q, limit):
    return [{"id": 9}], []


def pos_book(book, path):
    return lambda cid, limit: [{"book_id": book, "claims": [{"path": path}]}]


def never_find(q, limit):
    raise AssertionError("must not be called")


def test_a_concept_whose_claim_sits_in_a_relevant_passage_marks_the_gap():
    gaps, jobs = FakeGaps(), FakeJobs()
    out = route(gaps, jobs, find_9, pos_book(2, "x"))([gap(4)], 3)
    assert gaps.added == [(4, {"concept_route": True, "concept_id": 9,
                               "concept_question": "what is x?"})]
    assert jobs.enqueued == [("resolve_concepts", None, {"growth": True, "gaps": [4]})]
    assert out["reached"] == [4] and out["checked"] == 1 and out["resolve_job_id"] == "job-1"


def test_a_claim_in_another_book_with_the_same_path_does_not_count():
    gaps, jobs = FakeGaps(), FakeJobs()
    out = route(gaps, jobs, find_9, pos_book(3, "x"))([gap(4)], 3)
    assert gaps.added == [] and jobs.enqueued == [] and out["reached"] == []


def test_one_resolve_job_for_many_reached_gaps():
    gaps, jobs = FakeGaps(), FakeJobs()
    out = route(gaps, jobs, find_9, pos_book(2, "x"))([gap(4), gap(5)], 3)
    assert jobs.enqueued == [("resolve_concepts", None, {"growth": True, "gaps": [4, 5]})]
    assert out["reached"] == [4, 5]


def test_no_resolve_job_when_one_is_already_queued():
    gaps, jobs = FakeGaps(), FakeJobs(queued=True)
    out = route(gaps, jobs, find_9, pos_book(2, "x"))([gap(4)], 3)
    assert len(gaps.added) == 1 and jobs.enqueued == [] and out["resolve_job_id"] is None


def test_a_gap_already_marked_is_not_checked_again():
    gaps = FakeGaps(evidence={4: {"relevant": ["2:x"], "concept_route": True}})
    jobs = FakeJobs()
    out = route(gaps, jobs, never_find, pos_book(2, "x"))([gap(4)], 3)
    assert jobs.enqueued == [] and out["reached"] == []


def test_missing_gaps_are_not_checked():
    gaps, jobs = FakeGaps(), FakeJobs()
    out = route(gaps, jobs, never_find, pos_book(2, "x"))([gap(4, "missing")], 3)
    assert out["checked"] == 0


def test_a_question_without_a_concept_key_is_skipped():
    gaps, jobs = FakeGaps(questions={4: ["???", "free will"]}), FakeJobs()

    def find(q, limit):
        if q == "???":
            raise EmptyConceptQuery(q)
        return [{"id": 9}], []

    out = route(gaps, jobs, find, pos_book(2, "x"))([gap(4)], 3)
    assert out["reached"] == [4]
    assert gaps.added[0][1]["concept_question"] == "free will"


def test_an_error_on_one_gap_moves_on_to_the_next():
    gaps, jobs = FakeGaps(), FakeJobs()
    calls = [0]

    def positions(cid, limit):
        calls[0] += 1
        if calls[0] == 1:
            raise RuntimeError("qdrant down")
        return [{"book_id": 2, "claims": [{"path": "x"}]}]

    out = route(gaps, jobs, find_9, positions)([gap(4), gap(5)], 3)
    assert out["failed"] == 1 and out["reached"] == [5]
    assert [g for g, _ in gaps.added] == [5]


def test_an_error_reading_the_evidence_moves_on_to_the_next_gap():
    class Gaps(FakeGaps):
        def evidence(self, gap_id):
            if gap_id == 4:
                raise RuntimeError("postgres down")
            return super().evidence(gap_id)

    gaps, jobs = Gaps(), FakeJobs()
    out = route(gaps, jobs, find_9, pos_book(2, "x"))([gap(4), gap(5)], 3)
    assert out["failed"] == 1 and out["reached"] == [5]


def test_a_failed_enqueue_marks_nothing_so_the_gap_is_checked_again():
    class Jobs(FakeJobs):
        def enqueue(self, kind, book_id, params):
            raise RuntimeError("postgres down")

    gaps = FakeGaps()
    out = route(gaps, Jobs(), find_9, pos_book(2, "x"))([gap(4)], 3)
    assert gaps.added == [] and out["reached"] == [] and out["resolve_job_id"] is None


def test_a_failed_queue_lookup_marks_nothing():
    class Jobs(FakeJobs):
        def list_jobs(self, *a, **k):
            raise RuntimeError("postgres down")

    gaps = FakeGaps()
    out = route(gaps, Jobs(), find_9, pos_book(2, "x"))([gap(4)], 3)
    assert gaps.added == [] and out["reached"] == []


def test_a_gap_without_relevant_passages_is_skipped():
    gaps = FakeGaps(evidence={4: {}})
    out = route(gaps, FakeJobs(), never_find, pos_book(2, "x"))([gap(4)], 3)
    assert out["checked"] == 0


def test_max_questions_caps_the_questions_tried():
    gaps = FakeGaps(questions={4: ["a", "b", "c"]})
    asked = []

    def find(q, limit):
        asked.append(q)
        return [], []

    route(gaps, FakeJobs(), find, pos_book(2, "x"))([gap(4)], 2)
    assert asked == ["a", "b"]
