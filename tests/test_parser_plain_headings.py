"""Chapter titles written as plain `<p>`, with no class, no bold, no centring.

Kant's *Kritik der reinen Vernunft* (6342, 6343), Hegel's *Phänomenologie*
(6698) and the *Dao De Jing* (49965) mark every chapter with a bare
paragraph ("Vorrede", "I. Die sinnliche Gewißheit", "Chapter One"). No
strategy recognised them, so each book collapsed into one division and every
breadcrumb was the book title alone.
"""
from __future__ import annotations

from infrastructure.parsing.gutenberg_parser import GutenbergParser

_PROSE = ("<p>Das Wissen, welches zuerst oder unmittelbar unser Gegenstand ist, "
          "kann kein anderes sein als dasjenige, welches selbst unmittelbares "
          "Wissen ist, und wir haben uns ebenso unmittelbar zu verhalten.</p>")


def _tree(structure):
    def walk(divisions):
        return [(d.title, walk(d.divisions)) for d in divisions]
    return walk(structure.divisions)


def _parse(paragraphs: list[str]):
    body = "\n".join(paragraphs)
    html = f"<html><body><div>{body}</div></body></html>"
    return GutenbergParser().parse(html, {"id": 1, "title": "T"})


def test_plain_paragraph_titles_become_a_division_tree() -> None:
    structure = _parse([
        "<p>Vorrede</p>", _PROSE,
        "<p>Einleitung</p>", _PROSE,
        "<p>I. Die sinnliche Gewißheit; oder das Diese und das Meinen</p>", _PROSE,
        "<p>II. Gewißheit und Wahrheit der Vernunft</p>", _PROSE,
        "<p>A. Beobachtende Vernunft</p>", _PROSE,
        "<p>a. Beobachtung der Natur</p>", _PROSE,
        "<p>b. Beobachtung des Selbstbewußtseins</p>", _PROSE,
        "<p>B. Die Verwirklichung des vernünftigen Selbstbewußtseins</p>", _PROSE,
    ])

    assert structure.diagnostics.strategy == "pseudo"
    assert _tree(structure) == [
        ("Vorrede", []),
        ("Einleitung", []),
        ("Die sinnliche Gewißheit; oder das Diese und das Meinen", []),
        ("Gewißheit und Wahrheit der Vernunft", [
            ("A. Beobachtende Vernunft", [
                ("a. Beobachtung der Natur", []),
                ("b. Beobachtung des Selbstbewußtseins", []),
            ]),
            ("B. Die Verwirklichung des vernünftigen Selbstbewußtseins", []),
        ]),
    ]


def test_part_words_open_a_level_above_sections() -> None:
    structure = _parse([
        "<p>Der transzendentalen Elementarlehre Erster Teil Die transzendentale Ästhetik</p>",
        "<p>Der transzendentalen Ästhetik Erster Abschnitt Von dem Raume</p>", _PROSE, _PROSE,
        "<p>Der transzendentalen Ästhetik Zweiter Abschnitt Von der Zeit</p>", _PROSE, _PROSE,
        "<p>Der transzendentalen Elementarlehre Zweiter Teil Die transzendentale Logik</p>",
        _PROSE, _PROSE,
    ])

    tree = _tree(structure)
    assert [title for title, _ in tree] == [
        "Der transzendentalen Elementarlehre Erster Teil Die transzendentale Ästhetik",
        "Der transzendentalen Elementarlehre Zweiter Teil Die transzendentale Logik",
    ]
    assert [title for title, _ in tree[0][1]] == [
        "Der transzendentalen Ästhetik Erster Abschnitt Von dem Raume",
        "Der transzendentalen Ästhetik Zweiter Abschnitt Von der Zeit",
    ]


def test_spelled_out_chapter_numbers_are_headings() -> None:
    structure = _parse([
        "<p class=\"MsoNormal\">Chapter One</p>", _PROSE,
        "<p class=\"MsoNormal\">Chapter Two</p>", _PROSE,
        "<p class=\"MsoNormal\">Chapter Three</p>", _PROSE,
    ])

    assert [title for title, _ in _tree(structure)] == [
        "Chapter One", "Chapter Two", "Chapter Three"]


def test_a_contents_list_written_as_paragraphs_does_not_become_empty_divisions() -> None:
    contents = ["<p>Vorrede</p>", "<p>Einleitung</p>",
                "<p>I. Die sinnliche Gewißheit</p>", "<p>II. Die Wahrnehmung</p>"]
    structure = _parse([*contents, *[x for title in contents for x in (title, _PROSE)]])

    # The contents list itself stays as text of the front matter, as any
    # paragraph before the first division always has.
    content = [d for d in structure.divisions if d.role != "title_page"]
    assert [d.title for d in content] == [
        "Vorrede", "Einleitung", "Die sinnliche Gewißheit", "Die Wahrnehmung"]
    assert all(d.paragraphs for d in content)


def test_a_contents_list_survives_long_entries_and_spacing_drift() -> None:
    contents = [
        "<p>Inhalt:</p>",
        "<p>I.  Die sinnliche Gewißheit;oder das Diese und das Meinen</p>",
        "<p>II.  Die Wahrnehmung</p>",
        "<p>a.  Beobachtung der Natur b.  Die Beobachtung des Selbstbewußtseins in "
        "seiner Reinheit und in seiner Beziehung auf äußere Wirklichkeit; "
        "logische und psychologische Gesetze</p>",
        "<p>III.  Kraft und Verstand</p>",
    ]
    body = []
    for title in ("I. Die sinnliche Gewißheit; oder das Diese und das Meinen",
                  "II. Die Wahrnehmung", "III. Kraft und Verstand"):
        body += [f"<p>{title}</p>", _PROSE, _PROSE]
    structure = _parse([*contents, *body])

    content = [d for d in structure.divisions if d.role != "title_page"]
    assert [d.title for d in content] == [
        "Die sinnliche Gewißheit; oder das Diese und das Meinen",
        "Die Wahrnehmung", "Kraft und Verstand"]


def test_word_exported_html_where_every_line_looks_styled_still_finds_chapters() -> None:
    # Word wraps every run of text in <span>, so every short line "looks
    # styled". Too many of those to trust; the worded chapter titles still are.
    def span(text: str) -> str:
        return f'<p class="MsoNormal"><span>{text}</span></p>'
    lines = []
    for number in ("One", "Two", "Three", "Four"):
        lines += [span(f"Chapter {number}"), span("Heaven and earth"),
                  span("The ten thousand things"), span("Stillness"), _PROSE]

    structure = _parse(lines)

    assert [d.title for d in structure.divisions] == [
        "Chapter One", "Chapter Two", "Chapter Three", "Chapter Four"]


def test_german_front_matter_titles_get_their_role() -> None:
    structure = _parse(["<p>Vorrede</p>", _PROSE, "<p>Einleitung</p>", _PROSE,
                        "<p>I. Von der Logik überhaupt</p>", _PROSE])

    assert [d.role for d in structure.divisions] == ["preface", "introduction", "content"]


def test_short_sentences_are_not_promoted() -> None:
    structure = _parse([
        "<p>Gnädiger Herr!</p>", _PROSE,
        "<p>A. Smith kam am Morgen.</p>", _PROSE,
        "<p>Er schwieg.</p>", _PROSE,
        "<p>I. Kant schrieb.</p>", _PROSE,
    ])

    assert structure.diagnostics.strategy == "document"
