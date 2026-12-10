"""HTML utilities: ZIP extraction, tag-text helpers, boilerplate removal.
"""
from __future__ import annotations

import io
import re
import zipfile
from typing import List, Optional, Tuple

from bs4 import BeautifulSoup, NavigableString
from bs4.element import PreformattedString, Tag

from domain.parsing.book_structure import Illustration
from domain.parsing.label_rules import _normalize
from domain.parsing.paragraph import Mark, Paragraph


# ===========================================================================
# Zip -> HTML
# ===========================================================================

def extract_html_from_zip(content: bytes) -> str:
    with zipfile.ZipFile(io.BytesIO(content)) as z:
        candidates = [i for i in z.infolist()
                      if i.filename.lower().endswith((".htm", ".html")) and not i.is_dir()]
        if not candidates:
            raise ValueError("no .htm found inside the zip")
        raw = z.read(max(candidates, key=lambda i: i.file_size))
    m = re.search(rb'charset=["\']?\s*([\w\-]+)', raw[:4096], re.I)
    codec = m.group(1).decode("ascii", "ignore") if m else "utf-8"
    try:
        return raw.decode(codec, errors="replace")
    except LookupError:
        return raw.decode("utf-8", errors="replace")


def decode_html(raw: bytes) -> str:
    """An HTML file's bytes by the charset the file itself declares.

    A static mirror sends `Content-Type: text/html` with no charset, and
    `requests` then reads the body as ISO-8859-1: a UTF-8 book comes out as
    mojibake that still passes the coverage gate. Without a declaration, UTF-8
    if the bytes are valid UTF-8, else Windows-1252 (the old files)."""
    m = re.search(rb'charset=["\']?\s*([\w\-]+)', raw[:4096], re.I)
    if m:
        try:
            return raw.decode(m.group(1).decode("ascii", "ignore"), errors="replace")
        except LookupError:
            pass
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        return raw.decode("cp1252", errors="replace")


# ===========================================================================
# Cleanup and file metadata
# ===========================================================================

BOILERPLATE_SELECTORS = ["#pg-header", "#pg-footer", ".pg-boilerplate",
                         "#pg-start-separator", "#pg-end-separator",
                         "#pg-machine-header", "script", "style"]
CONTENT_BLOCKS = {"p", "blockquote", "pre", "table", "ul", "ol", "dl", "figure"}
HEADINGS = ["h1", "h2", "h3", "h4", "h5", "h6"]

RE_PG_MARKER = re.compile(r"\*{3}\s*(START|END) OF (?:THE|THIS)\s+PROJECT GUTENBERG", re.I)
RE_HEADER_FIELD = re.compile(r"^\s*(?P<key>[A-Za-z ]+?)\s*:\s*(?P<value>.+)$", re.S)
RE_TOC_TITLE = re.compile(r"^(contents?|table of contents|indice|sumario|conteudo|"
                          r"table des mati.res)\b", re.I)
RE_TITLE_CLASS = re.compile(r"chap|head|titl|subtit|sect|divis|part\b|book", re.I)
RE_NOTE_CLASS = re.compile(r"footnote|fnote|endnote|sidenote|marginnote|nota", re.I)
# Verse containers: poetry often uses <div class="poem"><div class="stanza">
# with lines in <span> tags — which are not CONTENT_BLOCKS, so without
# dedicated handling the poem's text is lost entirely.
RE_VERSE_CLASS = re.compile(r"poem|verse|stanza|strophe|vers[oa]|poes|canto", re.I)


INLINE_TAGS = {
    "a", "abbr", "b", "bdi", "bdo", "big", "cite", "code", "del", "em",
    "font", "i", "ins", "kbd", "mark", "q", "s", "samp", "small", "span",
    "strong", "sub", "sup", "time", "tt", "u", "var", "wbr",
}

# Page-number / Stephanus (margin) markers — removed from the paragraph text,
# same as sidenotes (e.g. <span class="stpagenum">419</span>Republic).
RE_PAGE_CLASS = re.compile(r"page ?n(?:um|o)|pagenumber|pageno|folio", re.I)

# Footnote-call anchors in the body (the superscript number) — the href/id
# points at the note, so we strip the marker from the text (e.g.
# <a href="#Footnoteintro1" id="FnAnchorintro1"><span class="sp">1</span></a>).
RE_NOTE_REF = re.compile(r"footnote|fnanchor|fnref|noteref|_ftn|#fn\d|#note", re.I)


def _text_with_marks(el: Tag) -> Tuple[str, List[Mark]]:
    """Plain text of the element + the marks (note/page/sidenote) that used to
    be silently discarded. Each mark records how many words come before it."""
    parts: List[str] = []
    marks: List[Mark] = []

    def _offset() -> int:
        return len("".join(parts).split())

    def _walk(node: Tag) -> None:
        for child in node.children:
            if isinstance(child, NavigableString):
                parts.append(str(child))
            elif isinstance(child, Tag):
                classes = " ".join(_classes(child))
                if RE_PAGE_CLASS.search(classes):
                    num = child.get_text(" ", strip=True)
                    if num:
                        marks.append(Mark(_offset(), "page", num))
                    continue
                if RE_NOTE_CLASS.search(classes):
                    content = child.get_text(" ", strip=True)
                    if content:                  # sidenote/margin note carries text
                        marks.append(Mark(_offset(), "sidenote", _normalize(content)))
                    continue
                if child.name == "a" and (
                        RE_NOTE_REF.search(child.get("href") or "")
                        or RE_NOTE_REF.search(child.get("id") or "")):
                    target = (child.get("href") or "").lstrip("#") or child.get("id") or ""
                    marks.append(Mark(_offset(), "note", target))
                    continue  # footnote call (superscript) does not enter the text
                if child.name == "br":
                    parts.append("\n")
                elif child.name in INLINE_TAGS:
                    _walk(child)
                else:
                    parts.append("\n")
                    _walk(child)
                    parts.append("\n")

    _walk(el)
    lines = [re.sub(r"\s+", " ", l).strip() for l in "".join(parts).split("\n")]
    return "\n".join(l for l in lines if l), marks


def _text(el: Tag) -> str:
    return _text_with_marks(el)[0]


def _classes(el: Tag) -> List[str]:
    value = el.get("class") or []
    return list(value) if isinstance(value, list) else [value]


def _epub_type(el: Tag) -> str:
    return el.get("epub:type") or el.get("epub_type") or ""


def _paragraph_type(el: Tag) -> str:
    classes = " ".join(_classes(el)).lower()
    if el.name == "blockquote" or "quote" in classes:
        return "quote"
    if el.name == "pre" or re.search(r"poem|verse|stanza", classes):
        return "verse"
    if RE_NOTE_CLASS.search(classes) or el.find_parent(class_=RE_NOTE_CLASS):
        return "note"
    if el.name in {"ul", "ol", "dl"}:
        return "list"
    if el.name == "table":
        return "table"
    return "text"


def _remove_legacy_boilerplate(body: Tag) -> None:
    children = [c for c in body.children if isinstance(c, Tag)]
    start = end = None
    for i, child in enumerate(children):
        m = RE_PG_MARKER.search(child.get_text(" ", strip=True)[:5000])
        if not m:
            continue
        if m.group(1).upper() == "START" and start is None:
            start = i
        elif m.group(1).upper() == "END" and end is None:
            end = i
    if end is not None:
        for child in children[end:]:
            if child.parent is not None:
                child.decompose()
    if start is not None:
        for child in children[:start + 1]:
            if child.parent is not None:
                child.decompose()
    for el in list(body.find_all(["pre", "p", "div", "span", "section"])):
        if el.parent is None:
            continue
        text = el.get_text(" ", strip=True)
        if len(text) < 400 and RE_PG_MARKER.search(text):
            el.decompose()


def _anchor_of(el: Tag) -> str:
    if el.get("id"):
        return el["id"]
    marker = el.find("a", id=True) or el.find("a", attrs={"name": True})
    if marker:
        return marker.get("id") or marker.get("name") or ""
    parent = el.find_parent(class_=re.compile(r"chapter|section|division", re.I))
    return parent.get("id", "") if parent is not None else ""


def _is_verse_container(el: Tag) -> bool:
    """div/section marked as poem/stanza whose real content lives in <span>/<br>."""
    if el.name not in {"div", "section", "p"}:
        return False
    if not RE_VERSE_CLASS.search(" ".join(_classes(el))):
        return False
    parent = el.find_parent(["div", "section"])
    while parent is not None:                     # stanza inside a poem already capturable
        if RE_VERSE_CLASS.search(" ".join(_classes(parent))):
            return False
        parent = parent.find_parent(["div", "section"])
    return True


def _lines_of(el: Tag) -> List[str]:
    """Lines of a verse/pre block. <pre> keeps indentation; verse uses _text's line breaks."""
    if el.name == "pre":
        lines = [l.rstrip() for l in el.get_text().split("\n")]
    else:
        lines = [l for l in _text(el).split("\n") if l]
    while lines and not lines[0].strip():          # trim empty lines at the edges
        lines.pop(0)
    while lines and not lines[-1].strip():
        lines.pop()
    return lines


def _items_of(el: Tag) -> List[str]:
    items: List[str] = []
    for li in el.find_all(["li", "dt", "dd"], recursive=True):
        if li.find_parent(["ul", "ol", "dl"]) is not el:
            continue                              # only the list's top level
        t = _normalize(_text(li).replace("\n", " "))
        if t:
            items.append(t)
    return items


def _cells_of(el: Tag) -> List[List[str]]:
    lines: List[List[str]] = []
    for tr in el.find_all("tr"):
        cells = [_normalize(_text(c).replace("\n", " "))
                for c in tr.find_all(["td", "th"], recursive=False)]
        if any(cells):
            lines.append(cells)
    return lines


def _paragraph_of(el: Tag, illustrations_target: Optional[List[Illustration]]) -> Optional[Paragraph]:
    if illustrations_target is not None:
        for img in el.find_all("img"):
            illustrations_target.append(Illustration(src=img.get("src", ""),
                                                      alt=img.get("alt", "")))
    type_ = "pre" if el.name == "pre" else _paragraph_type(el)
    if _is_verse_container(el):
        type_ = "verse"

    lines: List[str] = []
    items: List[str] = []
    cells: List[List[str]] = []
    marks: List[Mark] = []
    if type_ in ("verse", "pre"):
        lines = _lines_of(el)
        text = _normalize(" ".join(lines))
    elif type_ == "list":
        items = _items_of(el)
        text = _normalize(_text(el).replace("\n", " "))
    elif type_ == "table":
        cells = _cells_of(el)
        text = _normalize(_text(el).replace("\n", " "))
    else:
        raw, marks = _text_with_marks(el)
        text = _normalize(raw.replace("\n", " "))

    if not text and not items and not cells:
        return None
    # notes carry the anchor on the inner <a>; other paragraphs use their own id
    anchor = el.get("id", "") or (_anchor_of(el) if type_ == "note" else "")
    return Paragraph(number=0, path="", text=text, type=type_,
                     lines=lines, items=items, cells=cells, marks=marks,
                     page=None, anchor=anchor,
                     word_count=len(text.split()), character_count=len(text))


def _is_prose_string(node) -> bool:
    """A text node a reader sees. Comments, doctypes and CDATA are also
    NavigableStrings (`PreformattedString` subclasses) — `<!-- end chapter -->`
    is not prose."""
    return isinstance(node, NavigableString) and not isinstance(node, PreformattedString)


def _has_bare_text(nodes: List) -> bool:
    return any(_is_prose_string(n) and str(n).strip() for n in nodes)


def _split_at_double_br(run: List) -> List[List]:
    """Splits a run of inline nodes at every `<br>` followed by another `<br>`
    (whitespace between them ignored). A single `<br>` stays inside: it is a
    line break within the paragraph, not a paragraph boundary."""
    segments: List[List] = [[]]
    pending_br: List = []
    for node in run:
        if isinstance(node, Tag) and node.name == "br":
            pending_br.append(node)
            continue
        if isinstance(node, NavigableString) and not str(node).strip():
            (pending_br if pending_br else segments[-1]).append(node)
            continue
        brs = [n for n in pending_br if isinstance(n, Tag)]
        if len(brs) >= 2:
            segments.append([])
        elif pending_br:
            segments[-1].extend(pending_br)
        pending_br = []
        segments[-1].append(node)
    return segments


def wrap_loose_text(body: Tag) -> int:
    """Wraps bare prose that sits between block elements in a synthetic `<p>`.

    Some transcriptions carry a whole book as text nodes directly inside a
    `<div>`, one paragraph per `<br><br>`. Every strategy captures block
    elements only, so that prose used to vanish. Only runs that contain bare
    text are wrapped — a stray inline tag between two `<p>` keeps the
    behaviour it always had. Returns how many paragraphs were created.
    """
    created = 0
    containers = [body, *body.find_all(True)]
    for container in containers:
        if container.parent is None and container is not body:
            continue
        if (container.name in INLINE_TAGS or container.name in HEADINGS
                or container.name in CONTENT_BLOCKS or container.name == "br"
                or _is_verse_container(container)):
            continue
        if any(isinstance(p, Tag) and (p.name in CONTENT_BLOCKS or p.name in HEADINGS
                                       or _is_verse_container(p))
               for p in container.parents):
            continue

        runs: List[List] = [[]]
        for child in list(container.children):
            inline = isinstance(child, NavigableString) or child.name in INLINE_TAGS \
                or child.name == "br"
            if inline:
                runs[-1].append(child)
            elif runs[-1]:
                runs.append([])

        for run in runs:
            if not _has_bare_text(run):
                continue
            for segment in _split_at_double_br(run):
                if not _has_bare_text(segment):
                    continue
                wrapper = BeautifulSoup("", "lxml").new_tag("p")
                wrapper["data-loose"] = "1"
                segment[0].insert_before(wrapper)
                for node in segment:
                    wrapper.append(node.extract())
                created += 1
    return created


def _real_headings(body: Tag) -> List[Tag]:
    return [h for h in body.find_all(HEADINGS) if not h.get("data-synthetic")]
