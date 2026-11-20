"""`text_coverage` measures what the acervo will actually keep.

It used to count whitespace-separated words, before footnotes left the tree.
Three ways that lied: a script written without spaces counts a whole
paragraph as one word; a footnote with no id is discarded on write but still
counted as captured; and a title promoted from a plain paragraph is real
source text yet was counted as invented.
"""
from __future__ import annotations

import re

import pytest

from infrastructure.parsing.gutenberg_parser import GutenbergParser


def _chars(text: str) -> int:
    return len(re.sub(r"\s+", "", text))


def _parse(body: str):
    return GutenbergParser().parse(f"<html><body>{body}</body></html>",
                                   {"id": 1, "title": "T"})


def test_coverage_is_measured_in_characters() -> None:
    kept = "道可道非常道名可名非常名無名天地之始有名萬物之母"
    lost = "a margin summary of eleven words that never reaches any fragment"
    structure = _parse(f'<div><h2>一</h2><h2>二</h2><p>{kept}'
                       f'<span class="sidenote">{lost}</span></p></div>')

    expected = (_chars("一二") + _chars(kept)) / (_chars("一二") + _chars(kept) + _chars(lost))
    assert structure.diagnostics.text_coverage == pytest.approx(expected, abs=0.001)


def test_a_footnote_without_an_id_is_not_counted_as_captured() -> None:
    note = "Political Economy, in the Encyclopedia Metropolitana, second edition."
    structure = _parse(
        "<div><h2>I</h2><h2>II</h2>"
        "<p>Mill wrote on wages.</p>"
        f'<div class="footnote"><p>{note}</p></div></div>')

    assert [f.id for f in structure.footnotes] == [""]
    body = _chars("I II Mill wrote on wages.") + _chars(note)
    assert structure.diagnostics.text_coverage == pytest.approx(
        _chars("I II Mill wrote on wages.") / body, abs=0.001)


def test_a_footnote_with_an_id_is_captured() -> None:
    structure = _parse(
        "<div><h2>I</h2><h2>II</h2>"
        "<p>Mill wrote on wages.</p>"
        '<div class="footnote"><p id="fn1">Political Economy, 1850.</p></div></div>')

    assert [f.id for f in structure.footnotes] == ["fn1"]
    assert structure.diagnostics.text_coverage == 1.0


def test_titles_promoted_from_plain_paragraphs_are_source_text() -> None:
    prose = ("<p>Das Wissen, welches zuerst oder unmittelbar unser Gegenstand ist, "
             "kann kein anderes sein als dasjenige, welches selbst unmittelbares "
             "Wissen ist.</p>")
    structure = _parse("<div>" + "".join(
        f"<p>{title}</p>{prose}{prose}"
        for title in ("Vorrede", "Einleitung", "I. Die Wahrnehmung")) + "</div>")

    assert structure.diagnostics.strategy == "pseudo"
    assert not any(d.synthetic for d in structure.divisions)
    # "I." keeps its label without the dot: one character, not three titles.
    assert structure.diagnostics.text_coverage == pytest.approx(1.0, abs=0.005)
