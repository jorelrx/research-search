"""Everything Gutendex returns reaches BookStructure.

Six fields were dropped at `_structure_from_metadata`: bookshelves reached the
structure and died later, but summaries, editors, media_type and copyright
never entered the domain at all, and the raw title was destroyed by
`partition(":")` with no copy kept.
"""
from __future__ import annotations

from infrastructure.parsing.gutenberg_parser import _structure_from_metadata

PAYLOAD = {
    "id": 1497,
    "title": "The Republic",
    "authors": [{"name": "Plato", "birth_year": -428, "death_year": -348}],
    "translators": [{"name": "Jowett, Benjamin", "birth_year": 1817, "death_year": 1893}],
    "editors": [{"name": "Someone, Else", "birth_year": 1900, "death_year": 1980}],
    "summaries": ["\"The Republic\" by Plato is a Socratic dialogue."],
    "subjects": ["Justice -- Early works to 1800", "Classical literature"],
    "bookshelves": ["Category: Philosophy & Ethics", "Philosophy"],
    "languages": ["en"],
    "copyright": False,
    "media_type": "Text",
    "formats": {"text/html": "https://www.gutenberg.org/ebooks/1497.html.images"},
    "download_count": 18829,
}


def test_editors_are_captured() -> None:
    structure = _structure_from_metadata(PAYLOAD)
    assert [e.name for e in structure.editors] == ["Someone, Else"]


def test_summaries_are_captured() -> None:
    structure = _structure_from_metadata(PAYLOAD)
    assert structure.summaries == ['"The Republic" by Plato is a Socratic dialogue.']


def test_media_type_and_copyright_are_captured() -> None:
    structure = _structure_from_metadata(PAYLOAD)
    assert structure.media_type == "Text"
    assert structure.copyright is False


def test_raw_title_survives_the_subtitle_split() -> None:
    payload = dict(PAYLOAD, title="The Odyssey: Rendered into English prose")
    structure = _structure_from_metadata(payload)
    assert structure.title == "The Odyssey"
    assert structure.subtitle == "Rendered into English prose"
    assert structure.raw_title == "The Odyssey: Rendered into English prose"


def test_raw_title_is_kept_when_there_is_no_colon() -> None:
    """`Frankenstein; or, the modern prometheus` has no colon: the semicolon
    subtitle stays inside `title`, and `raw_title` is the only exact copy."""
    payload = dict(PAYLOAD, title="Frankenstein; or, the modern prometheus")
    structure = _structure_from_metadata(payload)
    assert structure.subtitle == ""
    assert structure.raw_title == "Frankenstein; or, the modern prometheus"


def test_source_metadata_is_the_exact_payload() -> None:
    structure = _structure_from_metadata(PAYLOAD)
    assert structure.source_metadata == PAYLOAD
    assert structure.source_metadata["download_count"] == 18829


def test_source_metadata_is_a_copy_not_an_alias() -> None:
    """A later mutation of the caller's dict must not rewrite what was stored."""
    payload = dict(PAYLOAD)
    structure = _structure_from_metadata(payload)
    payload["title"] = "mutated"
    assert structure.source_metadata["title"] == "The Republic"


def test_toc_entry_no_longer_carries_found_in_text() -> None:
    from domain.parsing.book_structure import TocEntry
    assert not hasattr(TocEntry(title="I"), "found_in_text")
