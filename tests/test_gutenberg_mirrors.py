"""Gutenberg's mirrors and its offline catalogue stand in for a source that is down.

`gutenberg.org` and `gutendex.com` went offline in November 2026. The mirrors
serve the same books under the same ids, and `pg_catalog.csv` answers the
searches Gutendex used to. Nothing here touches the network: the transport is
stubbed, and the catalogue is a few CSV lines written to `tmp_path`.
"""
from __future__ import annotations

import gzip
import io
import zipfile

import pytest
import requests

from domain.growth.books import candidate_from_row
from infrastructure.gutendex.catalog import PgCatalog, mirror_html_urls, parse_contributors
from infrastructure.gutendex.client import GutendexSource

CSV = (
    "Text#,Type,Issued,Title,Language,Authors,Subjects,LoCC,Bookshelves\r\n"
    '1656,Text,1999-02-01,Apology,en,"Plato, 428? BC-348? BC; Jowett, Benjamin, '
    '1817-1893 [Translator]","Classical literature; Philosophy, Ancient",B,'
    '"Philosophy; Category: Philosophy & Ethics"\r\n'
    '18269,Text,2006-04-27,"Pascal\'s Pensées",en,"Pascal, Blaise, 1623-1662",'
    "Philosophy; Apologetics,B,Category: Philosophy & Ethics\r\n"
    '55752,Text,2017-10-15,Dom Casmurro,pt,"Machado de Assis, 1839-1908",'
    "Adultério -- Ficção,PQ,\r\n"
    "90001,Sound,2010-01-01,Apology (audio),en,Plato,Philosophy,B,\r\n"
)


def _catalog(tmp_path) -> PgCatalog:
    folder = tmp_path / "catalog"
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "pg_catalog.csv.gz").write_bytes(gzip.compress(CSV.encode("utf-8")))
    return PgCatalog(tmp_path)


class _Response:
    def __init__(self, content: bytes = b"", status: int = 200) -> None:
        self.content = content
        self.status_code = status
        self.text = content.decode("utf-8", errors="replace")

    def raise_for_status(self) -> None:
        if self.status_code >= 400:
            raise requests.HTTPError(f"{self.status_code} for url")


class _Session:
    """Answers by URL prefix; everything else is the outage (503)."""

    def __init__(self, answers: dict[str, _Response]) -> None:
        self.answers = answers
        self.asked: list[str] = []
        self.headers: dict = {}

    def get(self, url, params=None, timeout=None):
        self.asked.append(url)
        for prefix, response in self.answers.items():
            if url.startswith(prefix):
                return response
        return _Response(status=503)


def _down(tmp_path, answers: dict[str, _Response] | None = None) -> GutendexSource:
    source = GutendexSource(cache_dir=str(tmp_path))
    source.session = _Session(answers or {})
    source.catalog = _catalog(tmp_path)
    return source


# ---- paths -----------------------------------------------------------------

def test_mirror_paths_follow_the_digit_layout() -> None:
    urls = mirror_html_urls(56852)

    assert ("https://aleph.pglaf.org/cache/epub/56852/pg56852-h.zip", True) in urls
    assert any(url.endswith("/5/6/8/5/56852/56852-h/56852-h.htm") and not is_zip
               for url, is_zip in urls)


def test_a_single_digit_id_lives_under_zero() -> None:
    assert any(url.endswith("/0/7/7-h/7-h.htm") for url, _ in mirror_html_urls(7))


# ---- catalogue -------------------------------------------------------------

def test_contributors_are_split_by_role_with_their_years() -> None:
    people = parse_contributors(
        "Plato, 428? BC-348? BC; Jowett, Benjamin, 1817-1893 [Translator]; "
        "Smith, John [Editor]; Doe, Jane, 1850- [Illustrator]")

    assert people["authors"] == [{"name": "Plato", "birth_year": -428, "death_year": -348}]
    assert people["translators"] == [
        {"name": "Jowett, Benjamin", "birth_year": 1817, "death_year": 1893}]
    assert people["editors"] == [
        {"name": "Smith, John", "birth_year": None, "death_year": None}]


def test_search_matches_every_word_in_title_or_author(tmp_path) -> None:
    catalog = _catalog(tmp_path)

    assert [r["id"] for r in catalog.search("pascal pensees")["results"]] == [18269]
    assert [r["id"] for r in catalog.search("plato")["results"]] == [1656]
    assert catalog.search("pascal apology")["results"] == []


def test_topic_matches_subjects_and_shelves_and_language_filters(tmp_path) -> None:
    catalog = _catalog(tmp_path)

    assert [r["id"] for r in catalog.search(topic="philosophy")["results"]] == [1656, 18269]
    assert [r["id"] for r in catalog.search(topic="adulterio", language="pt")["results"]] \
        == [55752]
    assert catalog.search(topic="philosophy", language="pt")["results"] == []


def test_a_row_is_shaped_like_gutendex_and_is_a_candidate(tmp_path) -> None:
    row = _catalog(tmp_path).book(1656)

    assert row["title"] == "Apology" and row["languages"] == ["en"]
    assert row["subjects"] == ["Classical literature", "Philosophy, Ancient"]
    assert row["download_count"] == 0 and row["catalog"] == "pg_catalog.csv"
    assert candidate_from_row(row).authors == ("Plato",)


def test_a_book_the_catalogue_does_not_have_is_none(tmp_path) -> None:
    assert _catalog(tmp_path).book(123456) is None


# ---- the source, with the main hosts down ----------------------------------

def test_html_comes_from_a_mirror_when_gutenberg_is_down(tmp_path) -> None:
    archive = io.BytesIO()
    with zipfile.ZipFile(archive, "w") as bundle:
        bundle.writestr("pg1656-images.html", "<html><body><p>How you</p></body></html>")
    source = _down(tmp_path, {
        "https://aleph.pglaf.org/cache/epub/1656/": _Response(archive.getvalue())})

    html, url = source.fetch_html_with_source(1656)

    assert "How you" in html and url.startswith("https://aleph.pglaf.org/")
    assert (tmp_path / "1656-h.html").exists()


def test_a_mirror_htm_is_decoded_by_its_own_charset(tmp_path) -> None:
    """A static mirror declares no charset in the header; `resp.text` would
    read a UTF-8 book as ISO-8859-1."""
    page = '<html><head><meta charset="utf-8"></head><body>coração</body></html>'
    response = _Response(page.encode("utf-8"))
    response.text = page.encode("utf-8").decode("latin-1")   # what requests gives
    source = _down(tmp_path, {"https://mirrors.xmission.com/": response})

    html, _url = source.fetch_html_with_source(55752)

    assert "coração" in html


def test_an_old_latin1_file_without_a_declaration_is_still_read() -> None:
    from infrastructure.parsing.html_utils import decode_html

    assert decode_html("<p>coração</p>".encode("latin-1")) == "<p>coração</p>"


def test_metadata_falls_back_to_the_catalogue_and_is_not_cached(tmp_path) -> None:
    source = _down(tmp_path)

    data = source.fetch_metadata(18269)

    assert data["title"] == "Pascal's Pensées"
    assert not (tmp_path / "18269.json").exists(), \
        "the poorer catalogue row must not shadow Gutendex's when it returns"


def test_metadata_of_an_unknown_book_still_raises(tmp_path) -> None:
    with pytest.raises(requests.RequestException):
        _down(tmp_path).fetch_metadata(123456)


def test_discover_falls_back_and_writes_no_query_cache(tmp_path) -> None:
    source = _down(tmp_path)

    answer = source.discover("plato")

    assert [r["id"] for r in answer["results"]] == [1656]
    assert not (tmp_path / "queries").exists()


def test_gutendex_is_not_asked_again_while_it_is_down(tmp_path) -> None:
    source = _down(tmp_path)

    source.discover("plato")
    source.discover("pascal")

    assert len([u for u in source.session.asked if "gutendex.com" in u]) == 1


def test_a_cached_gutendex_answer_survives_the_outage(tmp_path) -> None:
    """The breaker guards the network call, not the query cache in front of it."""
    source = GutendexSource(cache_dir=str(tmp_path))
    source.catalog = _catalog(tmp_path)
    source._get_json = lambda url, params=None: {"count": 1, "next": None,
                                                 "results": [{"id": 42}]}
    source.search("plato")
    source.session = _Session({})
    del source._get_json

    source.search("pascal")          # opens the breaker

    assert source.search("plato")["results"] == [{"id": 42}]


def test_gutendex_is_preferred_when_it_answers(tmp_path) -> None:
    source = GutendexSource(cache_dir=str(tmp_path))
    source.catalog = _catalog(tmp_path)
    source._get_json = lambda url, params=None: {"count": 1, "next": None,
                                                 "results": [{"id": 42}]}

    assert source.search("plato")["results"] == [{"id": 42}]
