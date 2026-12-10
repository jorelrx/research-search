from application.growth.choose_book import Choice
from application.growth.diary import GrowthDiary
from application.growth.launch_ingest import LaunchIngest
from domain.growth.books import Attempt, Candidate
from domain.jobs.job import Job


class FakeJobs:
    def __init__(self, jobs=()):
        self.enqueued = []
        self.jobs = {j.id: j for j in jobs}

    def get(self, job_id):
        return self.jobs.get(job_id)

    def enqueue(self, kind, book_id, params):
        self.enqueued.append((kind, book_id, params))
        return f"j{len(self.enqueued)}"

    def resume(self, job_id):
        self.resumed = getattr(self, "resumed", []) + [job_id]
        return self.jobs[job_id]


class FakeBooks:
    def __init__(self):
        self.started, self.attached = [], []

    def start_attempt(self, attempt):
        self.started.append(attempt)
        return 1

    def attach_jobs(self, attempt_id, ingest_job_id="", followup_job_id=""):
        self.attached.append((attempt_id, ingest_job_id, followup_job_id))


class FakeEvents:
    def __init__(self, error=None):
        self.error = error
        self.added = []

    def add(self, cycle_job_id, events):
        if self.error is not None:
            raise self.error
        self.added.append((cycle_job_id, list(events)))
        return len(events)


def choice(reason="why"):
    c = Candidate(11, "t", (), (), (), "", 0)
    return Choice(c, reason, (c,))


def launch(jobs, books, ingested=(), diary=None):
    return LaunchIngest(jobs, books, ingested=lambda book_id: book_id in ingested, diary=diary)


def test_a_launch_writes_the_choice_and_the_ingest_to_the_diary():
    events = FakeEvents()
    launch(FakeJobs(), FakeBooks(), diary=GrowthDiary(events))(
        choice("fits"), "demand", 4, "j7", ["q"])

    [(cycle_id, written)] = events.added
    assert cycle_id == "j7"
    assert [e.kind for e in written] == ["book_chosen", "ingest_launched"]
    chosen, launched = written
    assert (chosen.gap_id, chosen.book_id) == (4, 11)
    assert chosen.data == {"attempt_id": 1, "origin": "demand", "reason": "fits", "title": "t"}
    assert launched.data == {"attempt_id": 1, "ingest_job_id": "j1", "followup_job_id": "j2"}


def test_a_launch_without_a_diary_still_launches():
    jobs, books = FakeJobs(), FakeBooks()
    assert launch(jobs, books)(choice(), "demand", 4, "j7", ["q"]) == 1
    assert [k for k, _b, _p in jobs.enqueued] == ["ingest", "growth_followup"]
    assert books.attached == [(1, "j1", "j2")]


def test_a_diary_that_fails_never_fails_the_launch():
    jobs, books = FakeJobs(), FakeBooks()
    diary = GrowthDiary(FakeEvents(error=RuntimeError("down")))
    assert launch(jobs, books, diary=diary)(choice(), "demand", 4, "j7", ["q"]) == 1
    assert books.attached == [(1, "j1", "j2")]


def test_launch_enqueues_the_ingest_before_its_followup():
    jobs, books = FakeJobs(), FakeBooks()
    attempt_id = launch(jobs, books)(choice(), "growth", 4, "c", ["q"])
    assert attempt_id == 1
    assert jobs.enqueued == [
        ("ingest", 11, {"origin": "growth", "annotate": False, "gap_id": 4, "attempt_id": 1}),
        ("growth_followup", 11, {"ingest_job_id": "j1", "attempt_id": 1, "cycle_id": "c",
                                 "waits": 0, "chain": 0}),
    ]
    assert books.attached == [(1, "j1", "j2")]
    attempt = books.started[0]
    assert (attempt.gap_id, attempt.book_id, attempt.origin, attempt.state) == (4, 11, "growth", "pending")
    assert attempt.reason == "why" and attempt.questions == ("q",) and attempt.cycle_id == "c"
    assert attempt.shortlist == choice().shortlist
    assert attempt.preexisting is False


def test_launch_records_whether_the_book_was_already_ingested():
    """Read at launch: an ingest that later ends `skipped` is told apart from
    this growth ingest finishing after a restart."""
    books = FakeBooks()
    launch(FakeJobs(), books, ingested={11})(choice(), "demand", 4, "c", ["q"])
    assert books.started[0].preexisting is True


def test_a_user_launch_annotates_on_ingest():
    jobs = FakeJobs()
    launch(jobs, FakeBooks())(choice(), "user", None, "c", [], chain=2)
    assert jobs.enqueued[0][2]["origin"] == "user" and jobs.enqueued[0][2]["annotate"] is True
    assert jobs.enqueued[1][2]["chain"] == 2


def lost():
    return Attempt(4, 11, "demand", id=7, cycle_id="c", ingest_job_id="i7",
                   followup_job_id="f7")


def test_follow_again_queues_the_lost_followup_with_its_params():
    """The sweep's re-enqueue: the old followup's params (its `chain`), waits from zero."""
    old = Job("f7", "growth_followup", "cancelled", book_id=11, params={
        "ingest_job_id": "i7", "attempt_id": 7, "cycle_id": "c", "waits": 2, "chain": 1})
    jobs, books = FakeJobs([old]), FakeBooks()

    followup_id = launch(jobs, books).follow_again(lost())

    assert jobs.enqueued == [("growth_followup", 11, {
        "ingest_job_id": "i7", "attempt_id": 7, "cycle_id": "c", "waits": 0, "chain": 1})]
    assert books.attached == [(7, "", followup_id)] and followup_id == "j1"


def test_follow_again_without_the_old_job_rebuilds_the_params_from_the_attempt():
    jobs, books = FakeJobs(), FakeBooks()
    launch(jobs, books).follow_again(lost())
    assert jobs.enqueued == [("growth_followup", 11, {
        "ingest_job_id": "i7", "attempt_id": 7, "cycle_id": "c", "waits": 0, "chain": 0})]


def test_resume_followup_resumes_a_quota_stopped_followup_in_place():
    stopped = Job("f7", "growth_followup", "quota_exhausted", book_id=11)
    jobs, books = FakeJobs([stopped]), FakeBooks()

    assert launch(jobs, books).resume_followup(lost()) is True
    assert jobs.resumed == ["f7"] and jobs.enqueued == [] and books.attached == []


def test_resume_followup_leaves_other_states_and_missing_jobs_alone():
    for jobs in (FakeJobs([Job("f7", "growth_followup", "cancelled", book_id=11)]), FakeJobs()):
        assert launch(jobs, FakeBooks()).resume_followup(lost()) is False
        assert getattr(jobs, "resumed", []) == []
