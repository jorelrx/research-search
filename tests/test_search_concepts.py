"""`SearchConcepts`: label (English or Portuguese), alias, then the label
vectors — with fakes for the lexicon, the vector index and the embedder."""
from __future__ import annotations

import pytest

from application.annotation.search_concepts import SearchConcepts
from domain.annotation.concept_search import ConceptHit, EmptyConceptQuery

DENSE = [0.1] * 1024


class FakeEmbedder:
    def __init__(self) -> None:
        self.queries: list[str] = []

    def encode_query(self, text):
        self.queries.append(text)
        return DENSE, {}

    def encode_documents(self, texts):                            # pragma: no cover
        raise AssertionError("search never encodes documents")


class FakeLexicon:
    def __init__(self, hits=(), canonical=None, stats=None) -> None:
        self.hits = list(hits)
        self.canon = canonical
        self.stats = stats or {}
        self.lexical_calls: list[tuple] = []

    def lexical(self, key, limit):
        self.lexical_calls.append((key, limit))
        return list(self.hits)

    def canonical_many(self, ids):
        if self.canon is None:
            return {i: i for i in ids}
        return {i: self.canon[i] for i in ids if i in self.canon}

    def concepts(self, ids):
        out = {}
        for i in ids:
            books, claims = self.stats.get(i, (1, 1))
            out[i] = {"id": i, "label_en": f"C{i}", "label_pt": "", "aliases": [],
                      "books": books, "claims": claims}
        return out


class FakeIndex:
    def __init__(self, pages=None, error=None) -> None:
        self.pages = pages or {}
        self.error = error
        self.calls: list[tuple] = []

    def nearest(self, vector, limit, min_score, offset=0):
        self.calls.append((vector, limit, min_score, offset))
        if self.error:
            raise self.error
        return list(self.pages.get(offset, []))


def _search(lexicon, index, embedder=None, vector_limit=20, min_score=0.6, max_pages=5):
    return SearchConcepts(lexicon=lexicon, vectors=index, embedder=embedder or FakeEmbedder(),
                          min_score=min_score, vector_limit=vector_limit,
                          max_pages=max_pages)


def test_exact_label_pt_beats_alias_and_prefix() -> None:
    WILL, VOLITION, DESIRE = 1, 2, 3
    lexicon = FakeLexicon(
        hits=[ConceptHit(VOLITION, "label", 1.0), ConceptHit(DESIRE, "alias", 0.9),
              ConceptHit(WILL, "label", 1.0)],
        stats={WILL: (3, 10), VOLITION: (1, 10), DESIRE: (9, 99)})
    concepts, warnings = _search(lexicon, FakeIndex())("vontade", 10)
    assert [c["id"] for c in concepts] == [WILL, VOLITION, DESIRE]
    assert [c["match"] for c in concepts] == ["label", "label", "alias"]
    assert lexicon.lexical_calls == [("vontade", 10)]
    assert warnings == []


def test_vector_hits_fill_in_when_nothing_matches_literally() -> None:
    index = FakeIndex(pages={0: [(5, 0.71)]})
    concepts, _ = _search(FakeLexicon(), index)("o tempo vivido", 10)
    assert [(c["id"], c["match"], c["score"]) for c in concepts] == [(5, "vector", 0.71)]
    assert index.calls[0][0] is DENSE


def test_vector_hits_of_merged_or_deleted_concepts() -> None:
    index = FakeIndex(pages={0: [(9, 0.8), (7, 0.7), (404, 0.9)]})
    lexicon = FakeLexicon(canonical={9: 7, 7: 7})
    concepts, _ = _search(lexicon, index)("duração", 10)
    assert [(c["id"], c["score"]) for c in concepts] == [(7, 0.8)]


def test_stale_points_at_the_top_do_not_starve_the_shortlist() -> None:
    stale = [(101, 0.9), (102, 0.85), (103, 0.8)]
    live = [(11, 0.7), (12, 0.69), (13, 0.68)]
    lexicon = FakeLexicon(canonical={11: 11, 12: 12, 13: 13})
    index = FakeIndex(pages={0: stale, 3: live})
    concepts, _ = _search(lexicon, index, vector_limit=3)("x", 10)
    assert [c["id"] for c in concepts] == [11, 12, 13]
    assert [call[3] for call in index.calls] == [0, 3]

    # a page shorter than vector_limit ends the paging
    short = FakeIndex(pages={0: stale, 3: [(11, 0.7)]})
    _search(lexicon, short, vector_limit=3)("x", 10)
    assert [call[3] for call in short.calls] == [0, 3]

    # never more than max_pages calls
    endless = FakeIndex(pages={o: [(900 + o + i, 0.9) for i in range(3)]
                               for o in range(0, 300, 3)})
    _search(lexicon, endless, vector_limit=3, max_pages=4)("x", 10)
    assert len(endless.calls) == 4


def test_vector_failure_degrades_to_lexical() -> None:
    lexicon = FakeLexicon(hits=[ConceptHit(1, "label", 1.0)])
    concepts, warnings = _search(lexicon, FakeIndex(error=ConnectionError("refused\nmore")))(
        "vontade", 10)
    assert [c["id"] for c in concepts] == [1]
    assert warnings[0].startswith("concepts: vector search unavailable")
    assert "more" not in warnings[0]


def test_embedder_failure_degrades_to_lexical() -> None:
    class Broken(FakeEmbedder):
        def encode_query(self, text):
            raise RuntimeError("model gone")

    lexicon = FakeLexicon(hits=[ConceptHit(1, "label", 1.0)])
    concepts, warnings = _search(lexicon, FakeIndex(), embedder=Broken())("vontade", 10)
    assert [c["id"] for c in concepts] == [1]
    assert warnings == ["concepts: vector search unavailable: model gone"]


def test_query_without_letters_is_refused_before_encoding() -> None:
    embedder = FakeEmbedder()
    with pytest.raises(EmptyConceptQuery):
        _search(FakeLexicon(), FakeIndex(), embedder=embedder)("?!", 10)
    assert embedder.queries == []


def test_min_score_and_limit_reach_the_index() -> None:
    index = FakeIndex(pages={0: [(i, 0.9 - i / 100) for i in range(1, 21)]})
    embedder = FakeEmbedder()
    concepts, _ = _search(FakeLexicon(), index, embedder=embedder)("  duração  ", 5)
    assert index.calls[0] == (DENSE, 20, 0.6, 0)
    assert embedder.queries == ["duração"]
    assert [c["id"] for c in concepts] == [1, 2, 3, 4, 5]


def test_a_precomputed_dense_vector_is_used_instead_of_encoding() -> None:
    embedder, index = FakeEmbedder(), FakeIndex(pages={0: [(7, 0.8)]})
    concepts, warnings = _search(FakeLexicon(), index, embedder)("liberdade", 10,
                                                                 dense=[0.3] * 4)
    assert embedder.queries == []
    assert index.calls[0][0] == [0.3] * 4
    assert [c["id"] for c in concepts] == [7] and warnings == []
    # Without one, the query is encoded as before.
    _search(FakeLexicon(), FakeIndex(), embedder)("liberdade", 10)
    assert embedder.queries == ["liberdade"]
