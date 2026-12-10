"""The handlers bind a job to a use case, and a job's reporter to that use
case's progress. Nothing else — the use cases are unchanged."""
from __future__ import annotations

from types import SimpleNamespace

from domain.jobs.job import Job, JobKind, JobState
from presentation.api.handlers import build_handlers


class Recorder:
    def __init__(self, result=None) -> None:
        self.calls: list[tuple] = []
        self.progress = None
        self.result = result if result is not None else {"vectors": 3611}

    def __call__(self, *args, **kwargs):
        self.calls.append((args, kwargs))
        return self.result


class FakeContainer:
    def __init__(self) -> None:
        self.ingest_book = Recorder()
        self.reindex_book = Recorder(result=3611)
        self.store_book_vector = Recorder(result=True)
        self.store_book_vector.missing = lambda: [11, 2680]
        self.project_mind = Recorder(result={"Claim": 3})
        self.project_mind_inline = Recorder(result={"Claim": 3})
        # The growth jobs: the cycle, the followup of a growth ingest, and the
        # mind of the growth books (read only by `growth_mind`).
        self.run_growth_cycle = Recorder(result={"cycle": 1})
        self.growth_followup = Recorder(result={"attempt": 3})
        self.growth_books = _NoGrowthBooks()
        self.growth_diary = _DiaryRecorder()
        # `growth_mind` reads its time box from the settings at the start.
        self.growth_settings = SimpleNamespace(
            get=lambda: SimpleNamespace(mind_max_minutes=240))
        self.annotate_book_inline = Recorder(result={"failed": 0})
        self.relate_book_inline = Recorder(result={"failed": 0})
        self.resolve_concepts = Recorder(result={"merged_vector": 0})
        # The manual search tune (Fase 3).
        self.tune_search_job = Recorder(result={"ran": True})
        # Fase 4: books another version holds, brought into this one.
        self.inherit_books = Recorder(result={"from": "0.0.97", "enqueued": 2})
        self.book_ids = lambda: []


class _DiaryRecorder:
    """`GrowthDiary.write`'s signature: the cycle id, then events or a translator and its input."""

    def __init__(self) -> None:
        self.writes: list[tuple] = []

    def write(self, cycle_id, events, *args):
        self.writes.append((cycle_id, events(*args) if callable(events) else events))
        return 0


class _NoGrowthBooks:
    def mind_pending(self):
        return []

    def set_mind_phase(self, book_id, phase):
        raise AssertionError("no book is pending")


def _job(kind: str, params: dict | None = None) -> Job:
    return Job(id="j1", kind=kind, state=JobState.RUNNING, book_id=2680,
               params=params or {})


class Progress:
    job_id = "j1"

    def __init__(self) -> None:
        self.stages: list[str] = []

    def plan(self, labels): self.stages = list(labels)
    def note(self, text): pass
    def begin_stage(self, label, total=None): pass
    def set_total(self, total): pass
    def advance(self, amount=1): pass
    def detail(self, text): pass
    def end_stage(self, summary=""): pass


def test_ingest_handler_passes_reingest_through() -> None:
    container = FakeContainer()
    handlers = build_handlers(container)
    handlers[JobKind.INGEST](_job(JobKind.INGEST, {"reingest": True}), Progress())
    args, kwargs = container.ingest_book.calls[0]
    assert kwargs["reingest"] is True or args[1] is True


def test_ingest_handler_passes_the_explicit_coverage_override():
    container = FakeContainer()
    handlers = build_handlers(container)
    handlers[JobKind.INGEST](
        _job(JobKind.INGEST, {"allow_low_coverage": True}), Progress())
    assert container.ingest_book.calls[0][1] == {
        "reingest": False, "allow_low_coverage": True}


def test_ingest_handler_defers_annotation_for_growth_books() -> None:
    container = FakeContainer()
    build_handlers(container)[JobKind.INGEST](
        _job(JobKind.INGEST, {"origin": "growth", "annotate": False, "gap_id": 4}),
        Progress())
    assert container.ingest_book.calls[0][1] == {"reingest": False, "annotate": False}


def test_reindex_handler_reports_the_points_written() -> None:
    container = FakeContainer()
    handlers = build_handlers(container)
    result = handlers[JobKind.REINDEX](_job(JobKind.REINDEX), Progress())
    assert result["vectors"] == 3611


def test_backfill_encodes_only_the_books_without_a_vector() -> None:
    container = FakeContainer()
    handlers = build_handlers(container)
    result = handlers[JobKind.BACKFILL](_job(JobKind.BACKFILL, {"all": False}),
                                        Progress())
    assert result["books"] == 2


def test_every_kind_has_a_handler() -> None:
    handlers = build_handlers(FakeContainer())
    assert set(handlers) == {JobKind.INGEST, JobKind.REINDEX, JobKind.BACKFILL,
                           JobKind.LINK, JobKind.GRAPH_REBUILD,
                           JobKind.ANNOTATE, JobKind.ANNOTATE_BACKFILL,
                           JobKind.RESOLVE_CONCEPTS, JobKind.RELATE,
                           JobKind.RELATE_BACKFILL, JobKind.PROJECT_MIND,
                           JobKind.GROWTH_CYCLE, JobKind.GROWTH_FOLLOWUP,
                           JobKind.GROWTH_MIND, JobKind.TUNE_SEARCH,
                           JobKind.INHERIT_BOOKS, JobKind.GAP_ANALYSIS}


def test_the_inherit_handler_passes_the_version_and_its_job_id() -> None:
    container = FakeContainer()
    progress = Progress()
    result = build_handlers(container)[JobKind.INHERIT_BOOKS](
        _job(JobKind.INHERIT_BOOKS, {"from": "0.0.97"}), progress)
    assert result == {"from": "0.0.97", "enqueued": 2}
    assert container.inherit_books.calls == [(("0.0.97",), {"job_id": "j1"})]


def test_the_growth_handlers_read_their_container_fields() -> None:
    container = FakeContainer()
    handlers = build_handlers(container)
    params = {"ingest_job_id": "ing", "attempt_id": 3, "cycle_id": "c"}
    assert handlers[JobKind.GROWTH_FOLLOWUP](
        _job(JobKind.GROWTH_FOLLOWUP, params), Progress()) == {"attempt": 3}
    assert container.growth_followup.calls == [((params,), {})]
    progress = Progress()
    mind = handlers[JobKind.GROWTH_MIND](_job(JobKind.GROWTH_MIND), progress)
    # Nothing pending: the four stages open and no use case runs.
    assert mind["books"] == [] and len(progress.stages) == 4
    assert container.annotate_book_inline.calls == []
    assert container.resolve_concepts.calls == []
    assert container.project_mind_inline.calls == []
    # Both wrote to the diary, under the cycle id of their params (none for
    # the mind job here), and neither had anything to write.
    assert container.growth_diary.writes == [("c", []), ("", [])]


def test_resolve_concepts_passes_dry_run() -> None:
    container = FakeContainer()
    container.resolve_concepts = Recorder(result={"merged_vector": 2})
    handlers = build_handlers(container)
    result = handlers[JobKind.RESOLVE_CONCEPTS](
        _job(JobKind.RESOLVE_CONCEPTS, {"dry_run": True}), Progress())
    assert result == {"merged_vector": 2}
    assert container.resolve_concepts.calls == [((), {"dry_run": True})]


class _Linker:
    def __init__(self, fail_on=()) -> None:
        self.linked: list[int] = []
        self.progress = None
        self.fail_on = fail_on

    def __call__(self, book_id):
        if book_id in self.fail_on:
            raise RuntimeError("boom")
        self.linked.append(book_id)
        return 2


class _Graph:
    def __init__(self, events: list) -> None:
        self.events = events

    def wipe_version(self) -> int:
        self.events.append("wipe")
        return 7


def _graph_container(book_ids, fail_on=()):
    container = FakeContainer()
    container.link_echoes = _Linker()
    container.link_echoes_inline = _Linker(fail_on)
    container.book_ids = lambda: list(book_ids)
    container.graph = _Graph([])
    return container


def test_rebuild_wipes_the_version_once_before_linking() -> None:
    container = _graph_container([1, 2])
    events = container.graph.events
    linker = container.link_echoes_inline

    class Linker(_Linker):
        def __call__(self, book_id):
            events.append(book_id)
            return linker(book_id)

    container.link_echoes_inline = Linker()
    build_handlers(container)[JobKind.GRAPH_REBUILD](
        _job(JobKind.GRAPH_REBUILD), Progress())
    assert events == ["wipe", 1, 2]


def test_rebuild_links_every_book_in_order() -> None:
    container = _graph_container([1, 2, 3])
    result = build_handlers(container)[JobKind.GRAPH_REBUILD](
        _job(JobKind.GRAPH_REBUILD), Progress())
    assert container.link_echoes_inline.linked == [1, 2, 3]
    assert result == {"books": 3, "echoes": 6, "mind": {"Claim": 3}}


def test_rebuild_of_an_empty_acervo() -> None:
    container = _graph_container([])
    result = build_handlers(container)[JobKind.GRAPH_REBUILD](
        _job(JobKind.GRAPH_REBUILD), Progress())
    assert result == {"books": 0, "echoes": 0, "mind": {"Claim": 3}}


def test_rebuild_records_a_failing_book_and_continues() -> None:
    container = _graph_container([1, 2, 3], fail_on={2})
    result = build_handlers(container)[JobKind.GRAPH_REBUILD](
        _job(JobKind.GRAPH_REBUILD), Progress())
    assert container.link_echoes_inline.linked == [1, 3]
    assert result["failed"] == {2: "boom"}
    assert result["echoes"] == 4


def test_link_handler_links_the_jobs_book() -> None:
    container = _graph_container([])
    result = build_handlers(container)[JobKind.LINK](
        _job(JobKind.LINK), Progress())
    assert container.link_echoes.linked == [2680]
    assert result == {"book_id": 2680, "echoes": 2}


class _CountingProgress(Progress):
    def __init__(self) -> None:
        super().__init__()
        self.total = None
        self.done = 0
        self.notes: list[str] = []

    def set_total(self, total): self.total = total
    def advance(self, amount=1): self.done += amount
    def note(self, text): self.notes.append(text)


def test_rebuild_counts_books_not_windows() -> None:
    from application.thoughts.link_echoes import LinkEchoes
    from types import SimpleNamespace

    class Source:
        def __init__(self) -> None:
            self.progress = None

        def hits_for_book(self, book_id, k, min_score, min_words):
            self.progress.set_total(500)
            for _ in range(500):
                self.progress.advance()
            self.progress.note("noise")
            return []

    class Graph:
        def upsert_structure(self, book, fragments): pass
        def replace_echoes(self, book_id, echoes): return 0

    frag = SimpleNamespace(key="1:a", word_count=100, language="en", book_id=1,
                           path="a", division_path="", division_title="",
                           role="content", global_order=1)
    linker = LinkEchoes(
        fragments=SimpleNamespace(for_book=lambda b: [frag]),
        books=SimpleNamespace(get=lambda b: None), source=Source(),
        graph=Graph(), k=5, min_score=0.5, min_words=10, own_stages=False)
    container = FakeContainer()
    container.link_echoes = _Linker()
    container.link_echoes_inline = linker
    container.book_ids = lambda: [1, 2, 3]
    container.graph = _Graph([])
    progress = _CountingProgress()

    build_handlers(container)[JobKind.GRAPH_REBUILD](
        _job(JobKind.GRAPH_REBUILD), progress)

    assert (progress.total, progress.done) == (3, 3)
    assert not any("noise" in n or n.startswith("done") for n in progress.notes)


def test_rebuild_propagates_cancellation_and_does_not_record_it() -> None:
    import pytest
    from shared.exceptions import JobCancelled

    class Linker(_Linker):
        def __call__(self, book_id):
            if book_id == 2:
                raise JobCancelled("cancelled")
            return super().__call__(book_id)

    container = _graph_container([1, 2, 3])
    container.link_echoes_inline = Linker()
    with pytest.raises(JobCancelled):
        build_handlers(container)[JobKind.GRAPH_REBUILD](
            _job(JobKind.GRAPH_REBUILD), Progress())
    assert container.link_echoes_inline.linked == [1]


def test_rebuild_projects_the_mind_after_linking() -> None:
    container = _graph_container([1, 2])
    events = container.graph.events
    linker = container.link_echoes_inline

    class Linker(_Linker):
        def __call__(self, book_id):
            events.append(book_id)
            return linker(book_id)

    class Mind:
        progress = None

        def __call__(self):
            events.append("mind")
            return {"Claim": 9}

    container.link_echoes_inline = Linker()
    container.project_mind_inline = Mind()
    progress = Progress()
    result = build_handlers(container)[JobKind.GRAPH_REBUILD](
        _job(JobKind.GRAPH_REBUILD), progress)
    assert events == ["wipe", 1, 2, "mind"]
    assert progress.stages == ["1/2 relink books", "2/2 project mind"]
    assert result["mind"] == {"Claim": 9}


def test_project_mind_job_runs_the_use_case() -> None:
    container = FakeContainer()
    result = build_handlers(container)[JobKind.PROJECT_MIND](
        _job(JobKind.PROJECT_MIND), Progress())
    assert result == {"Claim": 3}
    assert container.project_mind.calls == [((), {})]
