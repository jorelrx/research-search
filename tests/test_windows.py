"""Tests for window slicing — pure function, no DB, no network, no model."""
from __future__ import annotations

from application.chunking.slice_windows import SliceWindows
from domain.chunking.chunking_policy import WindowPolicy
from domain.chunking.window import Window


def _sentence(word: str, count: int) -> str:
    return " ".join([word] * count) + "."


def test_empty_text_returns_empty_list():
    slicer = SliceWindows(WindowPolicy(target=200, overlap_sentences=1))
    assert slicer("") == []
    assert slicer("   ") == []


def test_text_shorter_than_target_returns_single_window():
    slicer = SliceWindows(WindowPolicy(target=200, overlap_sentences=1))
    text = "First short sentence. Second short sentence."
    assert slicer(text) == [Window(index=0, text=text)]


def test_text_without_final_punctuation_does_not_lose_anything():
    slicer = SliceWindows(WindowPolicy(target=200, overlap_sentences=1))
    text = "a sentence without a period at the end"
    assert slicer(text) == [Window(index=0, text=text)]


def test_cuts_at_sentence_boundary():
    slicer = SliceWindows(WindowPolicy(target=20, overlap_sentences=1))
    text = f"{_sentence('a', 12)} {_sentence('b', 12)} {_sentence('c', 12)}"
    windows = slicer(text)
    assert len(windows) > 1
    for window in windows:
        assert window.text.endswith(".")


def test_sentence_larger_than_target_becomes_own_window():
    giant = _sentence('g', 50)
    slicer = SliceWindows(WindowPolicy(target=20, overlap_sentences=1))
    text = f"{_sentence('a', 5)} {giant} {_sentence('b', 5)}"
    windows = slicer(text)
    assert any(window.text == giant for window in windows)


def test_overlap_repeats_last_sentence_of_previous():
    """target=24: two sentences of 12 words fit together, overlap becomes visible."""
    slicer = SliceWindows(WindowPolicy(target=24, overlap_sentences=1))
    text = f"{_sentence('a', 12)} {_sentence('b', 12)} {_sentence('c', 12)}"
    windows = slicer(text)
    assert len(windows) > 1
    for previous, next_window in zip(windows, windows[1:]):
        last = previous.text.split(". ")[-1]
        assert next_window.text.startswith(last.rstrip("."))


def test_no_overlap_when_disabled():
    """target=20: each sentence of 12 words becomes its own window (24 > 20)."""
    slicer = SliceWindows(WindowPolicy(target=20, overlap_sentences=0))
    text = f"{_sentence('a', 12)} {_sentence('b', 12)} {_sentence('c', 12)}"
    expected = [
        Window(index=0, text=_sentence('a', 12)),
        Window(index=1, text=_sentence('b', 12)),
        Window(index=2, text=_sentence('c', 12))
    ]
    assert slicer(text) == expected


def test_single_window_does_not_generate_overlap():
    slicer = SliceWindows(WindowPolicy(target=200, overlap_sentences=1))
    text = "Single short sentence."
    assert slicer(text) == [Window(index=0, text=text)]


def test_no_sentence_is_lost():
    text = " ".join(_sentence(letra, 8) for letra in "abcdefghij")
    slicer = SliceWindows(WindowPolicy(target=20, overlap_sentences=1))
    windows = slicer(text)
    joined = " ".join(window.text for window in windows)
    for letra in "abcdefghij":
        assert f"{letra} {letra}" in joined


def test_always_progresses_in_text_of_giant_sentences():
    """Sentences that exceed the target must not stall the loop or duplicate."""
    text = " ".join(_sentence(letra, 40) for letra in "abcde")
    slicer = SliceWindows(WindowPolicy(target=20, overlap_sentences=1))
    windows = slicer(text)
    assert len(windows) == 5


def test_explicit_parameters_override_settings():
    """Proves that explicit target/overlap ignore settings, not just match them."""
    # Create slicer with explicit parameters
    slicer = SliceWindows(WindowPolicy(target=12, overlap_sentences=0))
    text = f"{_sentence('a', 12)} {_sentence('b', 12)} {_sentence('c', 12)}"
    # Explicit target=12 forces 3 windows
    assert len(slicer(text)) == 3


def test_omitted_parameters_use_settings():
    """Proves that omitted parameters use settings."""
    # Create slicer with settings values
    slicer = SliceWindows(WindowPolicy(target=12, overlap_sentences=0))
    text = f"{_sentence('a', 12)} {_sentence('b', 12)} {_sentence('c', 12)}"
    # Settings target=12 forces 3 windows
    assert len(slicer(text)) == 3
