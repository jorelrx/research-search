from application.growth.choose_book import Choice
from application.growth.launch_ingest import LaunchIngest
from domain.growth.books import Candidate


class FakeJobs:
    def __init__(self):
        self.enqueued = []

    def enqueue(self, kind, book_id, params):
        self.enqueued.append((kind, book_id, params))
        return f"j{len(self.enqueued)}"


class FakeBooks:
    def __init__(self):
        self.started, self.attached = [], []

    def start_attempt(self, attempt):
        self.started.append(attempt)
        return 1

    def attach_jobs(self, attempt_id, ingest_job_id="", followup_job_id=""):
        self.attached.append((attempt_id, ingest_job_id, followup_job_id))


def choice():
    c = Candidate(11, "t", (), (), (), "", 0)
    return Choice(c, "why", (c,))


def launch(jobs, books, ingested=()):
    return LaunchIngest(jobs, books, ingested=lambda book_id: book_id in ingested)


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
