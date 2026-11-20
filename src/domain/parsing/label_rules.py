"""Heading/label analysis (numbering, ordinals, roman numerals) and role/type
classification. Stdlib only.

The recognition patterns (the regexes that match "PREFÁCIO", "CAPÍTULO",
"PREFACE", "CHAPTER"...) match the raw Portuguese/English Gutenberg headings.
The *classification output* — the `role`/`type` strings this module produces —
is the English vocabulary domain/parsing defines as canonical.
"""
from __future__ import annotations

import re
from typing import List, Optional, Tuple

from shared.utils.text import strip_accents

ROMAN_NUMERALS = {"I": 1, "V": 5, "X": 10, "L": 50, "C": 100, "D": 500, "M": 1000}

def roman_to_int(s: str) -> Optional[int]:
    s = s.upper().strip(". ")
    if not s or any(c not in ROMAN_NUMERALS for c in s):
        return None
    total, previous = 0, 0
    for c in reversed(s):
        value = ROMAN_NUMERALS[c]
        total = total - value if value < previous else total + value
        previous = max(previous, value)
    return total or None

DIVISION_WORDS = (r"(?:PARTE|PART|LIVRO|BOOK|LIBRO|TOMO|VOLUME|VOL|CAPITULO|"
                  r"CHAPTER|CHAPITRE|CAPITOLO|CAP|CANTO|CARTA|LETTER|ATO|ACT|"
                  r"ACTE|EPISODIO|SECAO|SECTION|CENA|SCENE|ESCENA)")
ORDINALS = {"PRIMEIR": 1, "SEGUND": 2, "TERCEIR": 3, "QUART": 4, "QUINT": 5,
            "SEXT": 6, "SETIM": 7, "OITAV": 8, "NON": 9, "DECIM": 10,
            "FIRST": 1, "SECOND": 2, "THIRD": 3, "FOURTH": 4, "FIFTH": 5,
            "SIXTH": 6, "SEVENTH": 7, "EIGHTH": 8, "NINTH": 9, "TENTH": 10}
RE_ORDINAL = (r"(?:PRIMEIR[AO]|SEGUND[AO]|TERCEIR[AO]|QUART[AO]|QUINT[AO]|SEXT[AO]|"
              r"SETIM[AO]|OITAV[AO]|NON[AO]|DECIM[AO]|FIRST|SECOND|THIRD|FOURTH|"
              r"FIFTH|SIXTH|SEVENTH|EIGHTH|NINTH|TENTH)")
RE_NUMBER = r"(?:[IVXLCDM]{1,7}(?![A-Za-z])|\d{1,4})"

RE_DIVISION = re.compile(
    rf"^\s*(?:(?P<ord1>{RE_ORDINAL})\s+)?{DIVISION_WORDS}\b\.?\s*"
    rf"(?:(?P<ord2>{RE_ORDINAL})|(?P<num>{RE_NUMBER}))?\s*[\.\:\-–—]?\s*(?P<rest>.*)$",
    re.I | re.S)
RE_NUMBER_ONLY = re.compile(rf"^\s*(?P<num>{RE_NUMBER})\s*[\.\)\-–—:]?\s*(?P<rest>.*)$", re.S)

def _clean(s: str) -> str:
    return re.sub(r"\s+", " ", s).strip(" .:—–-\t\n")

def _normalize(s: str) -> str:
    return re.sub(r"\s+", " ", s).strip()

def parse_heading(text: str) -> Tuple[str, str, Optional[int]]:
    """(title, label, detected_number) — informational only, never structural."""
    lines = [l for l in (x.strip() for x in text.split("\n")) if l]
    if not lines:
        return "", "", None
    head, tail = lines[0], " ".join(lines[1:])

    for regex in (RE_DIVISION, RE_NUMBER_ONLY):
        m = regex.match(strip_accents(head))
        if not m:
            continue
        num_txt = m.group("num") or ""
        number = int(num_txt) if num_txt.isdigit() else roman_to_int(num_txt)
        if number is None and regex is RE_DIVISION:
            target = strip_accents(m.group("ord1") or m.group("ord2") or "").upper()
            number = next((v for p, v in ORDINALS.items() if target.startswith(p)), None)
        if number is None or number > 999:
            continue
        cut = m.start("rest")
        label = _clean(head[:cut])
        if not label:
            continue
        title = _clean(" ".join(x for x in (head[cut:], tail) if x.strip()))
        return (title or label), label, number

    return _clean(" ".join(lines)), "", None

# --- semantic roles ----------------------------------------------------------
#
# Canonical role vocabulary (data values, not identifiers — these become
# Postgres column values downstream): content, preface, introduction, appendix,
# notes, glossary, index, bibliography, dedication, epigraph, acknowledgements,
# prologue, epilogue, title_page, colophon, plus a handful this function also
# produces that weren't in that initial list: transcriber_note,
# table_of_contents, list_of_illustrations, afterword, errata, biography.
# `title_page`/`colophon` are not produced here — they are forced elsewhere in
# the pipeline (front-matter/back-matter promotion, ported in a later task).

ROLES: List[Tuple[str, str, "re.Pattern[str]"]] = [
    # (role, preferred_position, regex over the title WITHOUT accents)
    ("transcriber_note", "any", re.compile(r"transcriber|transcritor|nota do (editor|revisor)", re.I)),
    ("table_of_contents", "front_matter", re.compile(r"^(contents?|table of contents|indice|sumario|conteudo|inhalt)\b", re.I)),
    ("list_of_illustrations", "front_matter", re.compile(r"(list of )?(illustrations|ilustracoes|figuras|plates)\b", re.I)),
    ("dedication", "front_matter", re.compile(r"^(dedicat|to my|a mem?oria de)", re.I)),
    ("epigraph", "front_matter", re.compile(r"^ep[i]?graf", re.I)),
    ("acknowledgements", "front_matter", re.compile(r"^(acknowledg|agradecimento)", re.I)),
    ("preface", "front_matter", re.compile(r"^(preface|prefacio|foreword|advertencia|ao leitor|"
                                            r"to the reader|preambulo|avant.propos|vorrede|vorwort)", re.I)),
    ("prologue", "front_matter", re.compile(r"^pr[oó]?log", re.I)),
    ("introduction", "front_matter", re.compile(r"^(introduction|introducao|introducc?ion|"
                                                 r"introductory|analysis|einleitung)\b", re.I)),
    ("epilogue", "back_matter", re.compile(r"^ep[i]?log", re.I)),
    ("afterword", "back_matter", re.compile(r"^(afterword|posfacio|conclusao|conclusion|l.envoi|nachwort)\b", re.I)),
    ("appendix", "back_matter", re.compile(r"^(appendix|apendice|anexo|supplement|anhang)", re.I)),
    ("notes", "back_matter", re.compile(r"^(notes?|notas)\b", re.I)),
    ("glossary", "back_matter", re.compile(r"^(glossary|glossario|vocabular)", re.I)),
    ("bibliography", "back_matter", re.compile(r"^(bibliograph|obras consultadas|references)", re.I)),
    ("index", "back_matter", re.compile(r"^index\b|indice (remissivo|onomastico|alfabetico)", re.I)),
    ("errata", "back_matter", re.compile(r"^errat", re.I)),
    ("biography", "back_matter", re.compile(r"(about the author|sobre o autor|biograph|memoir of)", re.I)),
]

EPUB_TYPE_TO_ROLE = {
    "preface": "preface", "foreword": "preface", "introduction": "introduction",
    "prologue": "prologue", "epilogue": "epilogue", "afterword": "afterword",
    "dedication": "dedication", "epigraph": "epigraph", "appendix": "appendix",
    "glossary": "glossary", "bibliography": "bibliography", "index": "index",
    "acknowledgments": "acknowledgements", "toc": "table_of_contents",
    "loi": "list_of_illustrations", "footnotes": "notes", "endnotes": "notes",
    "chapter": "content", "part": "content",
}

def classify_role(title: str, classes: List[str], epub_type: str = "") -> Tuple[str, str]:
    """Returns (role, preferred_position) for a top-level division."""
    if epub_type:
        for key, role in EPUB_TYPE_TO_ROLE.items():
            if key in epub_type.lower():
                position = next((pos for r, pos, _ in ROLES if r == role), "any")
                return role, position
    target = strip_accents(title)
    joined = " ".join(classes).lower()
    for role, position, regex in ROLES:
        if regex.search(target) or (role in joined and role != "notes"):
            return role, position
    return "content", "body"

RE_ROMAN_OR_NUMBER_ONLY = re.compile(r"^[IVXLCDMivxlcdm\d]+$")

# --- headings written as plain paragraphs ---------------------------------------
#
# Some transcriptions mark every chapter with a bare <p> — no class, no bold, no
# centring. The words below are what tells such a paragraph from prose; the
# level they return is relative (2 above 3 above 4 above 5), never absolute.

_PART_WORDS = r"(?:PART|PARTE|BOOK|LIVRO|LIBRO|LIVRE|VOLUME|TOMO|TOME|TEIL|BUCH|ABTEILUNG)"
_SECTION_WORDS = (r"(?:CHAPTER|CHAPITRE|CAPITULO|CAPITOLO|KAPITEL|ABSCHNITT|HAUPTSTUCK|"
                  r"SECTION|SECAO|CANTO|LETTER|CARTA|BRIEF)")
_SPELLED = (r"(?:ONE|TWO|THREE|FOUR|FIVE|SIX|SEVEN|EIGHT|NINE|TEN|ELEVEN|TWELVE|"
            r"THIRTEEN|FOURTEEN|FIFTEEN|SIXTEEN|SEVENTEEN|EIGHTEEN|NINETEEN|"
            r"(?:TWENTY|THIRTY|FORTY|FIFTY|SIXTY|SEVENTY|EIGHTY|NINETY)(?:[- ](?:ONE|TWO|"
            r"THREE|FOUR|FIVE|SIX|SEVEN|EIGHT|NINE))?|HUNDRED|UM|DOIS|TRES|UNO|DOS)")
_GERMAN_ORDINAL = (r"(?:ERST|ZWEIT|DRITT|VIERT|FUNFT|SECHST|SIEBENT|ACHT|NEUNT|ZEHNT|"
                   r"ELFT|ZWOLFT)\w*")
_COUNT = rf"(?:{RE_NUMBER}|{_SPELLED}|{RE_ORDINAL})"


def _numbered(words: str) -> "re.Pattern[str]":
    """A division word with its number, either order ("CHAPTER ONE", "FIRST
    PART", "ZWEITER ABSCHNITT"); German puts the ordinal mid-title."""
    return re.compile(
        rf"^(?:{words}\.?\s+{_COUNT}\b|{RE_ORDINAL}\s+{words}\b)"
        rf"|\b{_GERMAN_ORDINAL}\s+{words}\b")


_RE_PART = _numbered(_PART_WORDS)
_RE_SECTION = _numbered(_SECTION_WORDS)
_RE_ROMAN_TITLE = re.compile(r"^[IVXLC]{1,6}\.\s+[A-Z]")
# "A. Beobachtende Vernunft", "C.Der seiner selbst" — but not initials
# ("J. B. DE A. GARRETT"): the next word must continue in lowercase.
_RE_LETTER_TITLE = re.compile(r"^[A-Z]\.\s*[A-Z][a-z]")
_RE_SUBLETTER_TITLE = re.compile(r"^[a-z]\.\s+[A-Z]")
_RE_PARAGRAPH_SIGN = re.compile(r"^§\s*\d+")
_HEADING_ROLES = {"preface", "introduction", "prologue", "epilogue", "afterword",
                  "appendix", "dedication", "glossary", "bibliography", "index",
                  "table_of_contents"}


def plain_heading_level(text: str) -> Optional[int]:
    """Level (2-5) of a heading written as plain text, or None for prose.

    A heading is short and never closes like a sentence: "Er schwieg." and
    "I. Kant schrieb." stay prose however much they look numbered.
    """
    text = _normalize(text)
    if not text or len(text) > 100 or len(text.split()) > 14:
        return None
    if re.search(r"[.,;:!?]$", text):
        return None
    plain = strip_accents(text)
    upper = plain.upper()
    if _RE_PART.search(upper):
        return 2
    if _RE_SECTION.search(upper) or _RE_ROMAN_TITLE.match(plain):
        return 3
    if any(regex.pattern.startswith("^") and regex.search(plain)
           for role, _, regex in ROLES if role in _HEADING_ROLES):
        return 3
    if _RE_LETTER_TITLE.match(plain) or _RE_PARAGRAPH_SIGN.match(plain):
        return 4
    if _RE_SUBLETTER_TITLE.match(plain):
        return 5
    return None

# Detected label -> canonical division type (informational; the tree is positional).
TYPE_BY_WORD = {
    "PART": "part", "PARTE": "part", "LIVRO": "book", "BOOK": "book",
    "LIBRO": "book", "TOMO": "tome", "VOLUME": "volume", "VOL": "volume",
    "CANTO": "canto", "CAPITULO": "chapter", "CHAPTER": "chapter",
    "CHAPITRE": "chapter", "CAPITOLO": "chapter", "CAP": "chapter",
    "CARTA": "letter", "LETTER": "letter", "ATO": "act", "ACT": "act", "ACTE": "act",
    "CENA": "scene", "SCENE": "scene", "ESCENA": "scene", "SECAO": "section",
    "SECTION": "section", "EPISODIO": "episode",
}

def division_type_of(label: str) -> str:
    """Derives the type (chapter|part|book|…) from the label's first keyword."""
    for word in strip_accents(label).upper().split():
        type_ = TYPE_BY_WORD.get(word.strip(".:-"))
        if type_:
            return type_
    return ""
