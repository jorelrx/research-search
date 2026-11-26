"""Shared fixtures. The live tests write to the real database.

They do not, however, talk to Gutendex or Project Gutenberg: `no_external_calls`
below refuses those two hosts for the whole suite. See
`tests/test_no_external_calls.py` for why, and for what stays reachable.
"""
from __future__ import annotations

import urllib.request
from urllib.parse import urlparse

import pytest
import requests.adapters

EXTERNAL_HOSTS = ("gutendex.com", "gutenberg.org")


class ExternalCallInTest(RuntimeError):
    """A test tried to reach Gutendex or Project Gutenberg."""


def is_external_host(url: str) -> bool:
    """True for the two hosts no test may reach, and their subdomains."""
    host = (urlparse(str(url)).hostname or "").lower()
    return any(host == blocked or host.endswith(f".{blocked}")
               for blocked in EXTERNAL_HOSTS)


def _refuse(url: str) -> ExternalCallInTest:
    return ExternalCallInTest(
        f"a test tried to reach {url!r}. No test may call Gutendex or Project "
        f"Gutenberg: stub the fetch (`_get_json`, `fetch_html`) or use a "
        f"cached fixture instead."
    )


@pytest.fixture(autouse=True)
def no_external_calls(monkeypatch):
    """Refuses the two external hosts, in both HTTP clients this repo uses.

    Patched at the transport layer, not at `GutendexSource`, so a call reaches
    the guard however it was made — a hand-written `requests.get`, the client
    itself, or a use case several layers up. Everything else — Postgres,
    Qdrant, a local `acervo-api`, LM Studio — passes straight through, since
    the `live` tests need it.
    """
    send = requests.adapters.HTTPAdapter.send

    def guarded_send(self, request, **kwargs):
        if is_external_host(request.url):
            raise _refuse(request.url)
        return send(self, request, **kwargs)

    monkeypatch.setattr(requests.adapters.HTTPAdapter, "send", guarded_send)

    urlopen = urllib.request.urlopen

    def guarded_urlopen(url, *args, **kwargs):
        target = url.full_url if hasattr(url, "full_url") else url
        if is_external_host(target):
            raise _refuse(target)
        return urlopen(url, *args, **kwargs)

    monkeypatch.setattr(urllib.request, "urlopen", guarded_urlopen)


@pytest.fixture
def clean_book():
    """Removes book 999999 before and after, so a live test starts from nothing."""
    from infrastructure.persistence.postgres.connection import connect

    def wipe() -> None:
        with connect() as connection:
            connection.execute("DELETE FROM book WHERE id = 999999")

    wipe()
    yield 999999
    wipe()


TEST_VERSION = "0.0.98"


@pytest.fixture
def isolated_instance():
    """Skips unless this process points at the throwaway acervo
    (`ACERVO_VERSION=0.0.98`, created by `tools/test_instance.py up`): the live
    tests that write never run against a real one."""
    from infrastructure.config.settings import settings

    if settings().acervo_version != TEST_VERSION:
        pytest.skip(f"needs ACERVO_VERSION={TEST_VERSION} (tools/test_instance.py up)")
    return TEST_VERSION
