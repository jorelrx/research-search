"""One request per query, and every row it answered with.

Gutendex has no page-size parameter: a list response carries up to 32 results
and that number is fixed (`docs/GUTENDEX.md`). The `limit` this client used to
take was therefore never a filter the API applied — it was a truncation done
here, after the page had already been paid for, and a small one made `search`
follow `next` to collect rows it would then throw away. These tests pin the
replacement: ask once, keep everything, and report what Gutendex said about the
rest instead of fetching it.
"""
from __future__ import annotations

from infrastructure.gutendex.client import API_URL, GutendexSource


def _envelope(*ids: int, count: int | None = None,
              next_url: str | None = None) -> dict:
    return {
        "count": len(ids) if count is None else count,
        "next": next_url,
        "previous": None,
        "results": [{"id": book_id, "title": f"Book {book_id}",
                     "download_count": book_id} for book_id in ids],
    }


class _CountingSource(GutendexSource):
    """Counts network calls without making any, keyed by url *and* params —
    `discover`'s two fronts hit the same url with different parameters."""

    def __init__(self, cache_dir: str, payload: dict | None = None,
                 by_param: dict[str, dict] | None = None) -> None:
        super().__init__(cache_dir=cache_dir)
        self.payload = payload if payload is not None else _envelope(2680)
        self.by_param = by_param or {}
        self.calls: list[tuple[str, dict | None]] = []

    def _get_json(self, url: str, params: dict | None = None) -> dict:
        self.calls.append((url, params))
        for key, response in self.by_param.items():
            if params and key in params:
                return response
        return self.payload


def test_search_returns_the_whole_envelope(tmp_path) -> None:
    """`count` and `next` are how a caller learns there is more without
    fetching it — dropping them was what forced a second request to find out."""
    source = _CountingSource(str(tmp_path), payload=_envelope(
        2680, 55317, count=1287, next_url="https://gutendex.com/books/?page=2"))

    answer = source.search("Meditations")

    assert answer["count"] == 1287
    assert answer["next"] == "https://gutendex.com/books/?page=2"
    assert [row["id"] for row in answer["results"]] == [2680, 55317]


def test_search_asks_once_and_does_not_follow_next(tmp_path) -> None:
    """Prevents: a broad topic silently costing a request per page."""
    source = _CountingSource(str(tmp_path), payload=_envelope(
        1, 2, 3, next_url="https://gutendex.com/books/?page=2"))

    source.search("stoicism")

    assert len(source.calls) == 1
    assert source.calls[0][0] == API_URL


def test_search_keeps_every_row_the_page_carried(tmp_path) -> None:
    """Prevents: paying for 32 rows and returning 5 of them."""
    source = _CountingSource(str(tmp_path), payload=_envelope(*range(1, 33)))

    answer = source.search("stoicism")

    assert len(answer["results"]) == 32


def test_discover_keeps_every_candidate_from_both_fronts(tmp_path) -> None:
    source = _CountingSource(str(tmp_path), by_param={
        "search": _envelope(1, 2, 3),
        "topic": _envelope(3, 4, 5),
    })

    answer = source.discover("stoicism")

    assert {row["id"] for row in answer["results"]} == {1, 2, 3, 4, 5}
    assert len(source.calls) == 2, "one request per front, no pagination"


def test_discover_still_orders_by_download_count(tmp_path) -> None:
    source = _CountingSource(str(tmp_path), by_param={
        "search": _envelope(1, 9),
        "topic": _envelope(5),
    })

    answer = source.discover("stoicism")

    assert [row["id"] for row in answer["results"]] == [9, 5, 1]


def test_discover_reports_what_each_front_left_behind(tmp_path) -> None:
    """The replacement for a `limit`: the caller is told how much Gutendex has
    and where the next page is, rather than being handed a truncated list."""
    source = _CountingSource(str(tmp_path), by_param={
        "search": _envelope(1, count=1287, next_url="https://x/?page=2"),
        "topic": _envelope(2, count=8),
    })

    fronts = source.discover("stoicism")["fronts"]

    assert fronts["search"] == {"count": 1287, "next": "https://x/?page=2"}
    assert fronts["topic"] == {"count": 8, "next": None}


def test_search_one_reads_the_first_row_of_the_page(tmp_path) -> None:
    source = _CountingSource(str(tmp_path), payload=_envelope(2680, 55317))

    assert source.search_one("Meditations")["id"] == 2680
