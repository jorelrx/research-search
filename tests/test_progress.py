"""Progress reporting is a port: the use cases drive it, `presentation` renders it.

These tests use fakes for every collaborator — the point is the *sequence* of
progress calls, not what Postgres/Qdrant/Neo4j do with the data.
"""
from __future__ import annotations

from types import SimpleNamespace

import pytest

from application.ingestion.ingest_book import IngestBook
from application.knowledge.extract_entities import ExtractEntities
from application.vector_store.store_vectors import StoreVectors
from shared.contracts.progress import NullProgress


class SpyProgress:
    """Records the calls a use case makes, in order."""

    def __init__(self) -> None:
        self.calls: list[tuple] = []

    def begin_stage(self, label: str, total: int | None = None) -> None:
        self.calls.append(("begin_stage", label, total))

    def set_total(self, total: int) -> None:
        self.calls.append(("set_total", total))

    def advance(self, amount: int = 1) -> None:
        self.calls.append(("advance", amount))

    def end_stage(self, summary: str = "") -> None:
        self.calls.append(("end_stage", summary))

    def note(self, text: str) -> None:
        self.calls.append(("note", text))

    def names(self) -> list[str]:
        return [call[0] for call in self.calls]


def _structure(title: str = "Book", coverage: float = 0.99):
    return SimpleNamespace(
        title=title,
        diagnostics=SimpleNamespace(text_coverage=coverage, confidence=0.9, warnings=[]),
    )


def _fragment(number: int, indexable: bool = True):
    return SimpleNamespace(
        indexable=indexable, book_id=1, key=f"k{number}", path=f"/p{number}",
        work_key="w", breadcrumb="b", language="en", authors=[], role="content",
        voice="prose", type="paragraph", global_order=number, confidence=1.0,
        year=1900, text=f"text {number}",
    )


def _ingest_book(progress, fragments, store_vectors=None, extract_entities=None):
    return IngestBook(
        fetch_book=lambda book_id: (SimpleNamespace(id=book_id), _structure()),
        chunk_book=lambda structure: fragments,
        books=SimpleNamespace(save=lambda book: None),
        structure_writer=SimpleNamespace(save_structure=lambda s, f: None),
        fragments=SimpleNamespace(save_many=lambda f: len(f)),
        store_vectors=store_vectors or (lambda f: len(f)),
        store_graph=lambda s, f: None,
        extract_entities=extract_entities
        or (lambda book_id: {"book_id": book_id, "fragments": 0, "ok": 0, "error": 0}),
        state=SimpleNamespace(mark_stage=lambda *a, **k: None),
        min_coverage=0.9,
        progress=progress,
    )


def test_ingest_opens_and_closes_all_six_stages() -> None:
    progress = SpyProgress()
    _ingest_book(progress, [_fragment(1), _fragment(2)])(book_id=1342)

    labels = [call[1] for call in progress.calls if call[0] == "begin_stage"]
    assert len(labels) == 6
    assert labels[0].startswith("1/6") and labels[5].startswith("6/6")
    assert progress.names().count("end_stage") == 6


def test_ingest_below_coverage_still_closes_the_stage_it_opened() -> None:
    """A raise must not leave a stage open — the renderer would hang on it."""
    progress = SpyProgress()
    ingest = _ingest_book(progress, [])
    ingest.fetch_book = lambda book_id: (SimpleNamespace(id=book_id), _structure(coverage=0.5))

    with pytest.raises(Exception):
        ingest(book_id=1342)

    assert progress.names().count("begin_stage") == progress.names().count("end_stage")


def test_ingest_reports_no_progress_by_default() -> None:
    """`progress` defaults to NullProgress, so non-CLI callers pass nothing."""
    fragments = [_fragment(1)]
    ingest = IngestBook(
        fetch_book=lambda book_id: (SimpleNamespace(id=book_id), _structure()),
        chunk_book=lambda structure: fragments,
        books=SimpleNamespace(save=lambda book: None),
        structure_writer=SimpleNamespace(save_structure=lambda s, f: None),
        fragments=SimpleNamespace(save_many=lambda f: len(f)),
        store_vectors=lambda f: 1,
        store_graph=lambda s, f: None,
        extract_entities=lambda book_id: {"fragments": 0, "ok": 0, "error": 0},
        state=SimpleNamespace(mark_stage=lambda *a, **k: None),
        min_coverage=0.9,
    )
    assert isinstance(ingest.progress, NullProgress)
    assert ingest(book_id=1342)["fragments"] == 1


def test_store_vectors_advances_once_per_indexable_fragment() -> None:
    progress = SpyProgress()
    store = StoreVectors(
        vector_writer=SimpleNamespace(upsert_fragments=lambda prepared: len(prepared)),
        embedding_model=SimpleNamespace(
            encode_documents=lambda texts: ([[0.1]] * len(texts), [{}] * len(texts))),
        slicer=lambda text: [SimpleNamespace(text=text)],
        progress=progress,
    )

    store([_fragment(1), _fragment(2), _fragment(3, indexable=False)])

    assert progress.names().count("advance") == 2
    assert ("set_total", 2) in progress.calls


def test_extract_entities_sets_the_total_it_alone_knows() -> None:
    """The fragment count comes from the repository, after `IngestBook` opened
    stage 6 — hence `set_total`."""
    progress = SpyProgress()
    fragments = [("/p1", "text one", "en"), ("/p2", "text two", "en")]
    extract = ExtractEntities(
        nlp=SimpleNamespace(
            spacy_for=lambda language: (lambda text: SimpleNamespace(sents=[])),
            gliner=lambda: None, glirel=lambda: None),
        resolve_entity=lambda *a, **k: None,
        assertions=SimpleNamespace(
            fragments_for_book=lambda book_id: fragments,
            start_pass=lambda *a: 7, register_batch=lambda *a: None,
            mark_batch=lambda *a: None, finish_pass=lambda *a: None,
            save=lambda *a: None),
        consolidate=lambda book_ids: None,
        gliner_word_limit=200, gliner_threshold=0.5, glirel_threshold=0.5,
        glirel_top_k=1, tier=1.0, tier_label="local",
        progress=progress,
    )

    extract(book_id=1342)

    assert ("set_total", 2) in progress.calls
    assert progress.names().count("advance") == 2


def test_rich_progress_falls_back_to_plain_lines_when_not_a_terminal() -> None:
    """Redirected output (CI, a log file) must not get bar redraw noise."""
    from io import StringIO

    from rich.console import Console

    from presentation.progress.rich_reporter import RichProgress

    buffer = StringIO()
    console = Console(file=buffer, force_terminal=False, width=80)
    with RichProgress(console=console) as progress:
        progress.note("book 1342")
        progress.begin_stage("4/6 vectors to Qdrant")
        progress.set_total(2)
        progress.advance()
        progress.advance()
        progress.end_stage("2 vectors")

    output = buffer.getvalue()
    assert "book 1342" in output
    assert "4/6 vectors to Qdrant" in output
    assert "2 vectors" in output
    assert "\r" not in output


def test_rich_progress_runs_no_live_region_between_stages() -> None:
    """`search --interactive` and `infra reset` call input() between stages —
    a live region redrawing at the same time fights over the cursor."""
    from io import StringIO

    from rich.console import Console

    from presentation.progress.rich_reporter import RichProgress

    console = Console(file=StringIO(), force_terminal=True, width=80)
    with RichProgress(console=console) as progress:
        assert not progress.is_live       # nothing opened yet
        progress.begin_stage("loading the embedding model")
        assert progress.is_live
        progress.end_stage()
        assert not progress.is_live       # safe to call input() here
    assert not progress.is_live


def test_rich_progress_survives_an_exception_inside_a_stage() -> None:
    """The live region must close, or the traceback prints into a live table."""
    from io import StringIO

    from rich.console import Console

    from presentation.progress.rich_reporter import RichProgress

    console = Console(file=StringIO(), force_terminal=True, width=80)
    with pytest.raises(ValueError):
        with RichProgress(console=console) as progress:
            progress.begin_stage("4/6 vectors to Qdrant", total=10)
            raise ValueError("qdrant down")


def test_null_progress_accepts_the_whole_protocol() -> None:
    progress = NullProgress()
    progress.begin_stage("1/6 fetch", total=None)
    progress.set_total(10)
    progress.advance()
    progress.note("coverage 99%")
    progress.end_stage("done")
