"""Prose that lives as bare text between `<br>` tags, with no `<p>` around it.

Some Gutenberg transcriptions — Eça de Queiroz's *A Illustre Casa de Ramires*
(23145) and *Os Maias* (40409) among them — put a whole novel as text nodes
directly inside a `<div>`, one paragraph per `<br><br>`. The strategies only
ever captured block elements, so those books parsed to 0.1% coverage and the
ingestion gate refused them.
"""
from __future__ import annotations

from infrastructure.parsing.gutenberg_parser import GutenbergParser


def _paragraphs(structure):
    def walk(divisions):
        for division in divisions:
            yield from division.paragraphs
            yield from walk(division.divisions)
    return list(walk(structure.divisions))


_LOOSE = """<html><body><div>
<h2>I</h2>
<br><br>
Desde as quatro horas da tarde, no calor e silencio do domingo de
Junho, o Fidalgo da Torre <em>trabalhava</em>.<br>
<br>
<span class="pagenum">[2]</span> A livraria, clara e larga, escaiolada
d'azul, com pesadas estantes.<br>
<br>
<h2>II</h2>
<br>
O Fidalgo desceu ao jardim.
<p>Um paragrafo de verdade.</p>
</div></body></html>"""


def test_bare_text_between_double_br_becomes_paragraphs() -> None:
    structure = GutenbergParser().parse(_LOOSE, {"id": 1, "title": "T"})

    texts = [p.text for p in _paragraphs(structure)]

    assert texts == [
        "Desde as quatro horas da tarde, no calor e silencio do domingo de "
        "Junho, o Fidalgo da Torre trabalhava.",
        "A livraria, clara e larga, escaiolada d'azul, com pesadas estantes.",
        "O Fidalgo desceu ao jardim.",
        "Um paragrafo de verdade.",
    ]
    assert structure.diagnostics.text_coverage >= 0.95


def test_loose_paragraphs_land_in_the_division_that_precedes_them() -> None:
    structure = GutenbergParser().parse(_LOOSE, {"id": 1, "title": "T"})

    by_title = {d.title: [p.text for p in d.paragraphs] for d in structure.divisions}

    assert len(by_title["I"]) == 2
    assert by_title["II"] == ["O Fidalgo desceu ao jardim.", "Um paragrafo de verdade."]


def test_html_comments_between_blocks_are_not_prose() -> None:
    html = """<html><body><div class="chapter"><h2>I</h2>
    <p>Texto do capitulo.</p>
    <!-- end chapter -->
    </div></body></html>"""

    structure = GutenbergParser().parse(html, {"id": 1, "title": "T"})

    assert [p.text for p in _paragraphs(structure)] == ["Texto do capitulo."]


def test_text_already_inside_a_block_is_never_wrapped_twice() -> None:
    html = """<html><body><div><h2>I</h2>
    <blockquote>Citacao solta<br><br>em duas partes.</blockquote>
    </div></body></html>"""

    structure = GutenbergParser().parse(html, {"id": 1, "title": "T"})

    assert [p.text for p in _paragraphs(structure)] == ["Citacao solta em duas partes."]


def test_page_numbers_inside_loose_text_stay_marks() -> None:
    structure = GutenbergParser().parse(_LOOSE, {"id": 1, "title": "T"})

    second = _paragraphs(structure)[1]

    assert [(m.type, m.value) for m in second.marks] == [("page", "[2]")]
