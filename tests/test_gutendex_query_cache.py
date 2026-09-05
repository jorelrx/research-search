"""Search/list responses cache to disk, so a repeated query never hits the network.

`fetch_metadata` and `fetch_html` have been cached from the start; `search` was
not, and it is the slow one — the Gutendex list endpoint takes seconds to
answer, and `discover` calls it twice (once for `search`, once for `topic`) for
every single term. The catalogue does grow, so unlike the per-book metadata the
entry is refreshable on demand (`refresh=True`) rather than immutable.
"""
from __future__ import annotations

import json

from infrastructure.gutendex.client import API_URL, GutendexSource


def _envelope(*ids: int, next_url: str | None = None) -> dict:
    """A Gutendex list response, shaped like the real one."""
    return {
        "count": len(ids),
        "next": next_url,
        "previous": None,
        "results": [{"id": book_id, "title": f"Book {book_id}"} for book_id in ids],
    }


class _CountingSource(GutendexSource):
    """Counts network calls without making any.

    Overrides `_get_json`, the raw fetch, so the disk cache under test is the
    real one — only the socket is replaced.
    """

    def __init__(self, cache_dir: str, pages: dict[str, dict] | None = None,
                 payload: dict | None = None) -> None:
        super().__init__(cache_dir=cache_dir)
        self.pages = pages or {}
        self.payload = payload if payload is not None else _envelope(2680)
        self.calls: list[tuple[str, dict | None]] = []

    def _get_json(self, url: str, params: dict | None = None) -> dict:
        self.calls.append((url, params))
        return self.pages.get(url, self.payload)


def _query_files(tmp_path) -> list:
    return sorted((tmp_path / "queries").glob("*.json"))


def test_first_search_fetches_and_writes_a_cache_entry(tmp_path) -> None:
    source = _CountingSource(str(tmp_path), payload=_envelope(2680, 55317))

    results = source.search("Meditations", limit=5)

    assert [row["id"] for row in results] == [2680, 55317]
    assert len(source.calls) == 1
    files = _query_files(tmp_path)
    assert len(files) == 1
    entry = json.loads(files[0].read_text(encoding="utf-8"))
    assert entry["url"] == source.api_url
    assert entry["params"] == {"search": "Meditations"}
    assert entry["fetched_at"]
    assert entry["response"]["count"] == 2
    assert entry["response"]["next"] is None


def test_second_search_reads_the_cache_and_skips_the_network(tmp_path) -> None:
    source = _CountingSource(str(tmp_path), payload=_envelope(2680))

    source.search("Meditations", limit=5)
    again = source.search("Meditations", limit=5)

    assert len(source.calls) == 1, "second search must not touch the network"
    assert [row["id"] for row in again] == [2680]


def test_a_different_term_is_a_different_entry(tmp_path) -> None:
    source = _CountingSource(str(tmp_path))

    source.search("Meditations", limit=5)
    source.search("Republic", limit=5)

    assert len(source.calls) == 2
    assert len(_query_files(tmp_path)) == 2


def test_the_same_term_in_another_language_is_a_different_entry(tmp_path) -> None:
    """Every parameter is part of the key, not just the search term."""
    source = _CountingSource(str(tmp_path))

    source.search("Meditations", limit=5)
    source.search("Meditations", language="pt", limit=5)

    assert len(source.calls) == 2
    assert len(_query_files(tmp_path)) == 2


def test_search_and_topic_are_different_entries(tmp_path) -> None:
    """`discover` asks both fronts for the same word; they must not collide."""
    source = _CountingSource(str(tmp_path))

    source.search("stoicism", limit=5)
    source.search("", topic="stoicism", limit=5)

    assert len(source.calls) == 2
    assert len(_query_files(tmp_path)) == 2


def test_each_page_of_a_paginated_search_is_its_own_entry(tmp_path) -> None:
    page_two = "https://gutendex.com/books/?page=2"
    source = _CountingSource(str(tmp_path), pages={
        API_URL: _envelope(1, 2, next_url=page_two),
        page_two: _envelope(3, 4),
    })

    first = source.search("meditations", limit=4)

    assert [row["id"] for row in first] == [1, 2, 3, 4]
    assert len(source.calls) == 2
    assert len(_query_files(tmp_path)) == 2

    again = source.search("meditations", limit=4)

    assert len(source.calls) == 2, "both pages must come from disk"
    assert [row["id"] for row in again] == [1, 2, 3, 4]


def test_refresh_bypasses_the_cache_and_rewrites_it(tmp_path) -> None:
    source = _CountingSource(str(tmp_path), payload=_envelope(2680))

    source.search("Meditations", limit=5)
    source.payload = _envelope(2680, 55317)
    refreshed = source.search("Meditations", limit=5, refresh=True)

    assert len(source.calls) == 2
    assert [row["id"] for row in refreshed] == [2680, 55317]
    assert len(_query_files(tmp_path)) == 1, "refresh rewrites, it does not add"

    after = source.search("Meditations", limit=5)

    assert len(source.calls) == 2, "the rewritten entry serves the next call"
    assert [row["id"] for row in after] == [2680, 55317]


def test_discover_reuses_both_fronts_on_the_second_call(tmp_path) -> None:
    source = _CountingSource(str(tmp_path), payload=_envelope(2680))

    source.discover("stoicism", limit=5)
    source.discover("stoicism", limit=5)

    assert len(source.calls) == 2, "one call per front, then nothing"


def test_discover_refresh_reaches_the_network_again(tmp_path) -> None:
    source = _CountingSource(str(tmp_path), payload=_envelope(2680))

    source.discover("stoicism", limit=5)
    source.discover("stoicism", limit=5, refresh=True)

    assert len(source.calls) == 4


def test_no_cache_dir_means_no_query_caching(tmp_path) -> None:
    source = _CountingSource(str(tmp_path))
    source.cache_dir = None

    source.search("Meditations", limit=5)
    source.search("Meditations", limit=5)

    assert len(source.calls) == 2


def test_a_corrupt_entry_is_refetched_instead_of_raising(tmp_path) -> None:
    """A half-written file (a crash mid-write) must not poison every later call."""
    source = _CountingSource(str(tmp_path), payload=_envelope(2680))
    source.search("Meditations", limit=5)
    _query_files(tmp_path)[0].write_text("{not json", encoding="utf-8")

    results = source.search("Meditations", limit=5)

    assert len(source.calls) == 2
    assert [row["id"] for row in results] == [2680]


def test_non_ascii_round_trips(tmp_path) -> None:
    source = _CountingSource(str(tmp_path), payload={
        "count": 1, "next": None, "previous": None,
        "results": [{"id": 55752, "title": "Dom Casmurro",
                     "subjects": ["Adultério -- Ficção"]}],
    })

    source.search("Machado de Assis", limit=5)
    again = source.search("Machado de Assis", limit=5)

    assert len(source.calls) == 1, "the second call must come off disk"
    assert again[0]["subjects"] == ["Adultério -- Ficção"]


def test_an_empty_result_is_cached_like_any_other(tmp_path) -> None:
    """A term Gutendex has nothing for is the case most worth caching: the
    answer will not change, and re-asking costs the same seconds as a hit."""
    source = _CountingSource(str(tmp_path), payload=_envelope())

    first = source.search("qwertyuiop", limit=5)
    again = source.search("qwertyuiop", limit=5)

    assert first == [] and again == []
    assert len(source.calls) == 1, "an empty answer must not be re-asked"
    assert len(_query_files(tmp_path)) == 1
    entry = json.loads(_query_files(tmp_path)[0].read_text(encoding="utf-8"))
    assert entry["response"]["count"] == 0
    assert entry["response"]["results"] == []


def test_discover_does_not_re_ask_either_front_after_an_empty_answer(tmp_path) -> None:
    source = _CountingSource(str(tmp_path), payload=_envelope())

    source.discover("qwertyuiop", limit=5)
    source.discover("qwertyuiop", limit=5)

    assert len(source.calls) == 2, "one call per front, then nothing"


def test_a_miss_in_search_one_is_not_re_asked(tmp_path) -> None:
    """`search_one` raises on empty; the raise must not skip the cache write."""
    import pytest

    source = _CountingSource(str(tmp_path), payload=_envelope())

    for _ in range(2):
        with pytest.raises(LookupError):
            source.search_one("qwertyuiop")

    assert len(source.calls) == 1


def test_a_response_without_a_results_key_is_still_cached(tmp_path) -> None:
    """Gutendex answers an error as `{"detail": ...}`, with no `results` at
    all. That is still an answer, and re-asking it changes nothing."""
    source = _CountingSource(str(tmp_path), payload={"detail": "Not found."})

    assert source.search("qwertyuiop", limit=5) == []
    assert source.search("qwertyuiop", limit=5) == []
    assert len(source.calls) == 1
