"""Project Gutenberg without gutenberg.org: its mirrors and its offline catalogue.

Two things stand in when the main hosts are down:

- **the mirrors** serve the same files under the same ids, so the parser and
  every stored `book.id` stay as they are (`mirror_html_urls`);
- **`pg_catalog.csv`**, the catalogue Gutenberg publishes as one file, answers
  the searches Gutendex used to (`PgCatalog`). It is poorer than Gutendex: no
  `download_count`, no `summaries`, and no list of formats — a row cannot say
  whether the book has an HTML edition, so every `Text` row is offered and the
  fetch finds out.
"""
from __future__ import annotations

import csv
import gzip
import re
import time
import unicodedata
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import requests

# The foundation's own mirror: the only one that carries `cache/epub/` (the
# generated HTML zip) and the catalogue feed. Slow (~120 KB/s).
ALEPH = "https://aleph.pglaf.org"
# Mirrors of the files tree only: `/<digits>/<id>/<id>-h/<id>-h.htm`.
FILE_MIRRORS = (
    "https://mirrors.xmission.com/gutenberg",
    "https://www.mirrorservice.org/sites/ftp.ibiblio.org/pub/docs/books/gutenberg",
    ALEPH,
)
CATALOG_URL = f"{ALEPH}/cache/epub/feeds/pg_catalog.csv.gz"
CATALOG_DIR = "catalog"
CATALOG_FILE = "pg_catalog.csv.gz"
CATALOG_MAX_AGE = 30 * 24 * 3600
CATALOG_NAME = "pg_catalog.csv"
PAGE_SIZE = 32   # what a Gutendex list response carries

_YEARS = re.compile(r",\s*(\d+)?\??\s*(BC)?\s*-\s*(\d+)?\??\s*(BC)?\s*$")
_ROLE = re.compile(r"\s*\[([^\]]+)\]\s*$")
_ROLES = {"translator": "translators", "editor": "editors"}


def mirror_html_urls(book_id: int) -> List[Tuple[str, bool]]:
    """`(url, is_zip)` for a book's HTML on the mirrors, best first: the
    generated zip (the same file gutenberg.org serves), then the files tree."""
    book_id = int(book_id)
    digits = str(book_id)
    folder = "/".join(digits[:-1]) or "0"
    urls = [(f"{ALEPH}/cache/epub/{book_id}/pg{book_id}-h.zip", True)]
    urls.extend((f"{mirror}/{folder}/{book_id}/{book_id}-h/{book_id}-h.htm", False)
                for mirror in FILE_MIRRORS)
    return urls


def _year(digits: Optional[str], bc: Optional[str]) -> Optional[int]:
    if not digits:
        return None
    return -int(digits) if bc else int(digits)


def parse_contributors(field: str) -> Dict[str, List[dict]]:
    """The catalogue's `Authors` column as Gutendex's three lists.

    `"Plato, 428? BC-348? BC; Jowett, Benjamin, 1817-1893 [Translator]"`. A
    role Gutendex has no list for (illustrator, contributor…) is dropped, as
    Gutendex drops it."""
    people: Dict[str, List[dict]] = {"authors": [], "translators": [], "editors": []}
    for entry in (field or "").split(";"):
        entry = entry.strip()
        if not entry:
            continue
        kind = "authors"
        role = _ROLE.search(entry)
        if role:
            kind = _ROLES.get(role.group(1).strip().lower(), "")
            entry = entry[:role.start()]
        if not kind:
            continue
        birth = death = None
        years = _YEARS.search(entry)
        if years:
            birth = _year(years.group(1), years.group(2))
            death = _year(years.group(3), years.group(4))
            entry = entry[:years.start()]
        people[kind].append({"name": entry.strip(), "birth_year": birth,
                             "death_year": death})
    return people


def _fold(text: str) -> str:
    decomposed = unicodedata.normalize("NFKD", text or "")
    return "".join(c for c in decomposed if not unicodedata.combining(c)).casefold()


def _items(field: str) -> List[str]:
    return [item.strip() for item in (field or "").split(";") if item.strip()]


class PgCatalog:
    """`pg_catalog.csv`, downloaded once to `<cache_dir>/catalog/` and searched
    in memory, answering in the shape Gutendex does."""

    def __init__(self, cache_dir: Path | str, url: str = CATALOG_URL,
                 session: Optional[requests.Session] = None, timeout: int = 600) -> None:
        self.path = Path(cache_dir) / CATALOG_DIR / CATALOG_FILE
        self.url = url
        self.session = session or requests.Session()
        self.timeout = timeout
        self._rows: Optional[Dict[int, dict]] = None
        self._haystacks: Dict[int, Tuple[str, str]] = {}

    # ---- the file ----------------------------------------------------------

    def refresh(self) -> None:
        """Download the catalogue again, replacing the file only when whole."""
        response = self.session.get(self.url, timeout=(15, self.timeout))
        response.raise_for_status()
        gzip.decompress(response.content)   # a truncated download raises here
        self.path.parent.mkdir(parents=True, exist_ok=True)
        partial = self.path.with_suffix(".part")
        partial.write_bytes(response.content)
        partial.replace(self.path)
        self._rows = None

    def _ensure_file(self) -> None:
        if not self.path.exists():
            self.refresh()
        elif time.time() - self.path.stat().st_mtime > CATALOG_MAX_AGE:
            try:
                self.refresh()
            except (requests.RequestException, OSError):
                # An old catalogue still answers. Touch it so the next search
                # does not pay for another failed download.
                self.path.touch()

    def _load(self) -> Dict[int, dict]:
        if self._rows is not None:
            return self._rows
        self._ensure_file()
        csv.field_size_limit(10_000_000)
        rows: Dict[int, dict] = {}
        haystacks: Dict[int, Tuple[str, str]] = {}
        with gzip.open(self.path, "rt", encoding="utf-8", newline="") as handle:
            for line in csv.DictReader(handle):
                if line.get("Type") != "Text" or not (line.get("Text#") or "").isdigit():
                    continue
                row = self._row(line)
                rows[row["id"]] = row
                names = " ".join(p["name"] for kind in ("authors", "translators", "editors")
                                 for p in row[kind])
                haystacks[row["id"]] = (
                    _fold(f"{row['title']} {names}"),
                    _fold(" ; ".join(row["subjects"] + row["bookshelves"])),
                )
        self._rows, self._haystacks = rows, haystacks
        return rows

    @staticmethod
    def _row(line: dict) -> dict:
        book_id = int(line["Text#"])
        html = mirror_html_urls(book_id)
        return {
            "id": book_id,
            "title": " ".join((line.get("Title") or "").split()),
            **parse_contributors(line.get("Authors") or ""),
            "summaries": [],
            "subjects": _items(line.get("Subjects") or ""),
            "bookshelves": _items(line.get("Bookshelves") or ""),
            "languages": _items(line.get("Language") or ""),
            "copyright": None,
            "media_type": "Text",
            # Assumed, not known: the catalogue lists no formats.
            "formats": {"text/html": html[0][0]},
            "download_count": 0,
            "issued": line.get("Issued") or "",
            "catalog": CATALOG_NAME,
        }

    # ---- reads -------------------------------------------------------------

    def book(self, book_id: int) -> Optional[dict]:
        row = self._load().get(int(book_id))
        return dict(row) if row is not None else None

    def search(self, term: str = "", language: Optional[str] = None,
               topic: Optional[str] = None) -> Dict[str, Any]:
        """One Gutendex-shaped page: every word of `term` in title or
        contributor names, `topic` as a phrase in subjects or shelves. With no
        popularity to sort by, the lowest id comes first."""
        rows = self._load()
        words = _fold(term).split()
        phrase = _fold(topic or "").strip()
        languages = {code.strip().lower() for code in (language or "").split(",")
                     if code.strip()}
        found: List[dict] = []
        for book_id in sorted(rows):
            row = rows[book_id]
            names, topics = self._haystacks[book_id]
            if languages and not languages.intersection(row["languages"]):
                continue
            if any(word not in names for word in words):
                continue
            if phrase and phrase not in topics:
                continue
            found.append(dict(row))
        return {"count": len(found), "next": None, "previous": None,
                "results": found[:PAGE_SIZE], "source": CATALOG_NAME}
