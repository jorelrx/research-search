"""No test may reach gutendex.com or gutenberg.org.

Every test that exercises the source stubs the fetch and asserts against a
payload it wrote itself — an external call would make the suite slow, flaky and
dependent on a third party being up, and would assert nothing extra. The rule
is enforced by an autouse fixture in `conftest.py` rather than left to
discipline, so breaking it fails loudly instead of quietly costing 35 seconds.

Only those two hosts are refused. The `live` tests talk to Postgres, Qdrant and
a local `acervo-api`, and must keep working.
"""
from __future__ import annotations

import pytest
import requests

from conftest import ExternalCallInTest, is_external_host

from infrastructure.gutendex.client import GutendexSource


def test_a_direct_request_to_gutendex_is_refused() -> None:
    with pytest.raises(ExternalCallInTest):
        requests.get("https://gutendex.com/books", params={"search": "Meditations"})


def test_a_direct_request_to_gutenberg_is_refused() -> None:
    with pytest.raises(ExternalCallInTest):
        requests.get("https://www.gutenberg.org/files/11/11-h/11-h.htm")


def test_the_real_client_cannot_search(tmp_path) -> None:
    """The guard sits under `requests`, so it catches the client itself, not
    just a hand-written call."""
    with pytest.raises(ExternalCallInTest):
        GutendexSource(cache_dir=str(tmp_path)).search("Meditations")


def test_the_real_client_cannot_fetch_html(tmp_path) -> None:
    """`fetch_html` swallows each failed attempt into its fallback cascade, so
    the guard surfaces inside the `RuntimeError` it raises when every URL has
    failed — refused, one by one, without a socket being opened."""
    with pytest.raises(RuntimeError, match="No test may call Gutendex"):
        GutendexSource(cache_dir=str(tmp_path)).fetch_html(11)


def test_the_real_client_cannot_fetch_metadata(tmp_path) -> None:
    with pytest.raises(ExternalCallInTest):
        GutendexSource(cache_dir=str(tmp_path)).fetch_metadata(11)


@pytest.mark.parametrize("url", [
    "https://gutendex.com/books",
    "http://gutendex.com/books/?page=2",
    "https://www.gutenberg.org/ebooks/2680.html.images",
    "https://gutenberg.org/cache/epub/11/pg11-h.zip",
    "https://aleph.pglaf.org/cache/epub/11/pg11-h.zip",
    "https://mirrors.xmission.com/gutenberg/1/11/11-h/11-h.htm",
    "https://www.mirrorservice.org/sites/ftp.ibiblio.org/pub/docs/books/gutenberg/1/11/11-h/11-h.htm",
])
def test_both_hosts_and_their_subdomains_are_external(url: str) -> None:
    assert is_external_host(url)


@pytest.mark.parametrize("url", [
    "http://127.0.0.1:8000/search?q=amor+fati",
    "http://localhost:6333/collections",
    "http://127.0.0.1:1234/v1/chat/completions",
])
def test_local_services_stay_reachable(url: str) -> None:
    """Postgres, Qdrant, `acervo-api` and LM Studio are what the `live` tests
    need; blocking them would break the suite the rule is meant to protect."""
    assert not is_external_host(url)
