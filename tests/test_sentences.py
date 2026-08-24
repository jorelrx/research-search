"""The sentence boundary, pinned where two callers now share it.

`SliceWindows` slices windows for the embedder and `tools/generate_gold.py`
extracts literal questions from the same prose. A change to the boundary moves
both, so it is pinned here rather than inside either one.
"""
from __future__ import annotations

from application.chunking.slice_windows import SliceWindows
from domain.chunking.chunking_policy import WindowPolicy
from domain.chunking.sentences import split_sentences


def test_splits_on_sentence_final_punctuation() -> None:
    assert split_sentences("One. Two! Three?") == ["One.", "Two!", "Three?"]


def test_keeps_every_character() -> None:
    """No text may be dropped: a window is built by joining these back."""
    text = "The King and Queen were seated.  A great crowd assembled about them!"

    assert " ".join(split_sentences(text)) == " ".join(text.split())


def test_empty_text_yields_nothing() -> None:
    assert split_sentences("") == []
    assert split_sentences("   ") == []


def test_an_abbreviation_makes_an_extra_boundary() -> None:
    """Known cost of the simple heuristic, pinned so it is not mistaken for a
    regression later — `generate_gold` filters these out on its own side."""
    assert split_sentences("A dinner at Mr. Taylor's house.") == [
        "A dinner at Mr.", "Taylor's house."]


def test_slice_windows_uses_the_same_boundary() -> None:
    """The refactor must not move a single window edge."""
    text = ("The King and Queen of Hearts were seated upon their throne. "
            "A great crowd was assembled about them. "
            "The Knave was standing before them, in chains.")

    windows = SliceWindows(WindowPolicy(target=12, overlap_sentences=0))(text)

    assert [w.text for w in windows] == [
        " ".join(group) for group in (
            split_sentences(text)[0:1], split_sentences(text)[1:2],
            split_sentences(text)[2:3])
    ]
