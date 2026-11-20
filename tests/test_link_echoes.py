"""LinkEchoes with fakes: no Neo4j, no Qdrant, no Postgres.

What is worth pinning here is the orchestration — which stages open, what gets
filtered before the source is asked, and that a book with no text fails loudly
instead of silently writing an empty graph.
"""
from __future__ import annotations

import pytest

from application.thoughts.link_echoes import LinkEchoes
from domain.chunking.fragment import Fragment
from domain.documents.book import Book
from domain.thoughts.echo import WindowHit
from shared.contracts.progress import NullProgress
from shared.exceptions import SourceNotFound


class FakeFragments:
    def __init__(self, fragments):
        self._fragments = fragments

    def for_book(self, book_id):
        return list(self._fragments)


class FakeBooks:
    def get(self, book_id):
        # `BookRepository.get` returns a Book, so the fake must too.
        return Book(id=book_id, work_key="w", title="T", publication_year=1800)


class FakeSource:
    def __init__(self, hits):
        self.hits = hits
        self.calls = []

    def hits_for_book(self, book_id, k, min_score, min_words):
        self.calls.append((book_id, k, min_score, min_words))
        return list(self.hits)


class FakeGraph:
    def __init__(self):
        self.structure = None
        self.echoes = None

    def upsert_structure(self, book, fragments):
        self.structure = (book, fragments)

    def replace_echoes(self, book_id, echoes):
        self.echoes = (book_id, echoes)
        return len(echoes)

    def apply_constraints(self):
        pass


def _fragment(book_id, path, words=200):
    return Fragment(book_id=book_id, path=path, work_key="w", global_order=1,
                    text="x " * words, word_count=words,
                    division_path="1", division_title="One")


def test_writes_structure_and_edges_and_returns_the_count():
    graph = FakeGraph()
    source = FakeSource([WindowHit("11:1.p1", "84:2.p1", 0.9)])
    use_case = LinkEchoes(fragments=FakeFragments([_fragment(11, "1.p1")]),
                          books=FakeBooks(), source=source, graph=graph,
                          k=5, min_score=0.8, min_words=40)

    written = use_case(11)

    assert written == 1
    assert graph.structure[0]["id"] == 11
    assert graph.echoes[0] == 11
    assert graph.echoes[1][0].src_key == "11:1.p1"


def test_short_fragments_are_dropped_before_the_edge_is_written():
    graph = FakeGraph()
    source = FakeSource([WindowHit("11:1.short", "84:2.p1", 0.9)])
    use_case = LinkEchoes(
        fragments=FakeFragments([_fragment(11, "1.short", words=10)]),
        books=FakeBooks(), source=source, graph=graph,
        k=5, min_score=0.8, min_words=40)

    assert use_case(11) == 0
    assert graph.echoes[1] == []


def test_a_book_with_no_text_raises_instead_of_writing_nothing():
    use_case = LinkEchoes(fragments=FakeFragments([]), books=FakeBooks(),
                          source=FakeSource([]), graph=FakeGraph(),
                          k=5, min_score=0.8, min_words=40)
    with pytest.raises(SourceNotFound):
        use_case(11)


class RecordingProgress(NullProgress):
    def __init__(self):
        self.calls = []

    def plan(self, labels):
        self.calls.append("plan")

    def begin_stage(self, *args, **kwargs):
        self.calls.append("begin_stage")

    def end_stage(self, *args, **kwargs):
        self.calls.append("end_stage")


def test_node_data_comes_from_book_and_first_fragment_language():
    graph = FakeGraph()
    use_case = LinkEchoes(fragments=FakeFragments([_fragment(11, "1.p1")]),
                          books=FakeBooks(), source=FakeSource([]), graph=graph,
                          k=5, min_score=0.8, min_words=40)
    use_case(11)
    book, rows = graph.structure
    assert book == {"id": 11, "title": "T", "language": "en", "year": 1800}
    assert rows[0]["key"] == "11:1.p1" and rows[0]["word_count"] == 200


def test_link_owns_its_stages_by_default():
    progress = RecordingProgress()
    LinkEchoes(fragments=FakeFragments([_fragment(11, "1.p1")]),
               books=FakeBooks(), source=FakeSource([]), graph=FakeGraph(),
               k=5, min_score=0.8, min_words=40, progress=progress)(11)
    assert progress.calls.count("plan") == 1
    assert progress.calls.count("begin_stage") == 3


def test_link_inside_a_callers_stage_opens_no_stage():
    progress = RecordingProgress()
    LinkEchoes(fragments=FakeFragments([_fragment(11, "1.p1")]),
               books=FakeBooks(), source=FakeSource([]), graph=FakeGraph(),
               k=5, min_score=0.8, min_words=40, progress=progress,
               own_stages=False)(11)
    assert progress.calls == []
