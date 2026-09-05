"""`DiscoverBooks` hands the source a `refresh` flag it does not interpret.

The use case knows nothing about caching — that is the adapter's business — but
it has to carry the caller's intent across, or `?refresh=true` would stop at the
router and the disk entry would never be rewritten.
"""
from __future__ import annotations

from application.documents.discover_books import DiscoverBooks


class _RecordingSource:
    def __init__(self) -> None:
        self.calls: list[dict] = []

    def discover(self, term, language=None, refresh=False):
        self.calls.append({"term": term, "language": language,
                           "refresh": refresh})
        return {"results": [{"id": 2680, "title": "Meditations"}],
                "fronts": {"search": {"count": 1, "next": None},
                           "topic": {"count": 0, "next": None}}}


def test_discover_defaults_to_the_cached_answer() -> None:
    source = _RecordingSource()

    DiscoverBooks(source)("stoicism")

    assert source.calls[0]["refresh"] is False


def test_refresh_reaches_the_source() -> None:
    source = _RecordingSource()

    DiscoverBooks(source)("stoicism", refresh=True)

    assert source.calls[0]["refresh"] is True


def test_results_pass_through_untouched() -> None:
    """The use case returns the raw Gutendex rows; shaping is the router's job."""
    answer = DiscoverBooks(_RecordingSource())("stoicism")

    assert answer["results"] == [{"id": 2680, "title": "Meditations"}]


def test_the_fronts_envelope_reaches_the_caller() -> None:
    """`count` and `next` are the whole replacement for the old `limit` — a
    use case that dropped them would put the caller back to guessing."""
    answer = DiscoverBooks(_RecordingSource())("stoicism")

    assert answer["fronts"]["search"] == {"count": 1, "next": None}
