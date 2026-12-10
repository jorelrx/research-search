"""Shared fixtures. The live tests write to the real database — never to a
protected acervo version (`pytest_collection_modifyitems` below skips them).

They do not, however, talk to Gutendex or Project Gutenberg: `no_external_calls`
below refuses those two hosts for the whole suite. See
`tests/test_no_external_calls.py` for why, and for what stays reachable.
"""
from __future__ import annotations

import urllib.request
from urllib.parse import urlparse

import pytest
import requests.adapters

# The last three are Gutenberg's mirrors (`infrastructure/gutendex/catalog.py`):
# the client falls back to them, so a guard without them lets a test download.
EXTERNAL_HOSTS = ("gutendex.com", "gutenberg.org",
                  "pglaf.org", "xmission.com", "mirrorservice.org")


class ExternalCallInTest(RuntimeError):
    """A test tried to reach Gutendex or Project Gutenberg."""


def is_external_host(url: str) -> bool:
    """True for the hosts no test may reach, and their subdomains."""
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

# The acervos that serve someone (the legacy one, the forge's, production):
# no `live` test runs against them, reading or writing.
PROTECTED_VERSIONS = ("1.0", "1.0.1", "1.1.0", "1.1.1")
PROTECTED_REASON = "protected acervo version; live tests never run against production"


def live_guard(markers: set[str], version: str | None) -> str | None:
    """The skip reason for a test with these marker names under `version`,
    or `None` to let it run. A `live` test is skipped under a protected
    version (or one that could not be read) unless it is also
    `live_readonly`, a marker kept for tests proven to only read."""
    if "live" not in markers or "live_readonly" in markers:
        return None
    if version is None or version in PROTECTED_VERSIONS:
        return PROTECTED_REASON
    return None


def _effective_version() -> str | None:
    """The version a test process would serve, read now (not the cached
    `settings()`): `None` when it cannot be read, which counts as protected."""
    try:
        from infrastructure.config.settings import Settings

        return Settings().acervo_version
    except Exception:                                             # noqa: BLE001
        return None


def pytest_collection_modifyitems(config, items):
    """Skips every `live` test under a protected acervo version."""
    live = [item for item in items if item.get_closest_marker("live") is not None]
    if not live:
        return
    version = _effective_version()
    for item in live:
        reason = live_guard({mark.name for mark in item.iter_markers()}, version)
        if reason is not None:
            item.add_marker(pytest.mark.skip(reason=reason))


@pytest.fixture
def isolated_instance():
    """Skips unless this process points at the throwaway acervo
    (`ACERVO_VERSION=0.0.98`, created by `tools/test_instance.py up`): the live
    tests that write never run against a real one."""
    from infrastructure.config.settings import settings

    if settings().acervo_version != TEST_VERSION:
        pytest.skip(f"needs ACERVO_VERSION={TEST_VERSION} (tools/test_instance.py up)")
    return TEST_VERSION
