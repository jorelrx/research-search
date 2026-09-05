"""fetch_metadata caches to disk, like fetch_html already does.

`.cache_gutendex/` holds `{id}-h.html` since the beginning; the JSON beside it
never was cached, so every ingest and every reingest paid a network round trip
for metadata that does not change.
"""
from __future__ import annotations

import json

from infrastructure.gutendex.client import GutendexSource


class _CountingSource(GutendexSource):
    """Counts network calls without making any."""

    def __init__(self, cache_dir: str, payload: dict) -> None:
        super().__init__(cache_dir=cache_dir)
        self.payload = payload
        self.calls = 0

    def _get_json(self, url: str, params: dict | None = None) -> dict:
        self.calls += 1
        return self.payload


def test_first_call_fetches_and_writes_cache(tmp_path) -> None:
    source = _CountingSource(str(tmp_path), {"id": 1497, "title": "The Republic"})

    data = source.fetch_metadata(1497)

    assert data["title"] == "The Republic"
    assert source.calls == 1
    cached = json.loads((tmp_path / "1497.json").read_text(encoding="utf-8"))
    assert cached == data


def test_second_call_reads_cache_and_skips_the_network(tmp_path) -> None:
    source = _CountingSource(str(tmp_path), {"id": 1497, "title": "The Republic"})

    source.fetch_metadata(1497)
    again = source.fetch_metadata(1497)

    assert source.calls == 1, "second call must not touch the network"
    assert again["title"] == "The Republic"


def test_cache_survives_non_ascii(tmp_path) -> None:
    """Portuguese titles must round-trip; the file is written as UTF-8."""
    source = _CountingSource(str(tmp_path), {"id": 55752, "title": "Dom Casmurro",
                                             "subjects": ["Adultério -- Ficção"]})

    source.fetch_metadata(55752)
    again = source.fetch_metadata(55752)

    assert again["subjects"] == ["Adultério -- Ficção"]


def test_no_cache_dir_means_no_caching(tmp_path) -> None:
    source = _CountingSource(str(tmp_path), {"id": 11})
    source.cache_dir = None

    source.fetch_metadata(11)
    source.fetch_metadata(11)

    assert source.calls == 2
