"""Gutendex client: API paging, disk cache (`.cache_gutendex/`), ZIP->HTM fallback.

When gutendex.com or gutenberg.org do not answer, Gutenberg's mirrors and its
offline catalogue stand in (`catalog.py`): the HTML is tried on the mirrors
after the main hosts, and a search or a book's metadata that Gutendex failed
to give comes from `pg_catalog.csv`. Nothing the catalogue answered is written
to the caches Gutendex fills, so the richer answer wins once it is back.

Three things are cached, all under `.cache_gutendex/`: a book's metadata
(`{id}.json`), its HTML body (`{id}-h.html`), and — the slow one — every list
query, under `queries/`, one file per distinct request.

`GutendexSource` only fetches raw bytes/JSON; it parses nothing. Parsing is
`GutenbergParser`'s job (`infrastructure/parsing/gutenberg_parser.py`), invoked by
`application.parsing.parse_document.ParseDocument`.
"""
from __future__ import annotations

import hashlib
import json
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import requests

from infrastructure.parsing.html_utils import decode_html, extract_html_from_zip

from .catalog import PgCatalog, mirror_html_urls

API_URL = "https://gutendex.com/books"
ZIP_URL = "https://www.gutenberg.org/cache/epub/{id}/pg{id}-h.zip"
HTM_URL = "https://www.gutenberg.org/files/{id}/{id}-h/{id}-h.htm"
USER_AGENT = "acervo/2.0 (research script; contact: your-email@example.com)"
TIMEOUT = 600
# A host that is down often does not refuse: it hangs. Ten minutes is for a
# slow book body, not for a connection that never opens, nor for Gutendex's
# JSON: measured on 2026-12-02, gutendex.com accepted the connection and then
# stalled for 113 s before answering anything.
CONNECT_TIMEOUT = 15
JSON_TIMEOUT = 30
# After Gutendex fails, how long the catalogue answers without asking it again.
GUTENDEX_RETRY_AFTER = 600
# List responses live under their own subdirectory, named by a hash of the
# request: the per-book files beside them are named by id and stay readable.
QUERY_CACHE_DIR = "queries"


class GutendexSource:
    """Implements `domain.parsing.ports.BookSource` against the Gutendex API."""

    def __init__(self, api_url: str = API_URL, cache_dir: Optional[str] = ".cache_gutendex",
                 timeout: int = TIMEOUT) -> None:
        self.api_url = api_url
        self.timeout = timeout
        self.cache_dir = Path(cache_dir) if cache_dir else None
        if self.cache_dir:
            self.cache_dir.mkdir(parents=True, exist_ok=True)
        self.session = requests.Session()
        self.session.headers.update({"User-Agent": USER_AGENT})
        self.catalog: Optional[PgCatalog] = (
            PgCatalog(self.cache_dir, session=self.session, timeout=timeout)
            if self.cache_dir else None)
        self._down_until = 0.0

    def _get_json(self, url: str, params: Optional[dict] = None) -> dict:
        resp = self.session.get(url, params=params,
                                timeout=(CONNECT_TIMEOUT, min(JSON_TIMEOUT, self.timeout)))
        resp.raise_for_status()
        return resp.json()

    def _ask_gutendex(self, ask):
        """Run one Gutendex request, remembering a failure for a while so the
        calls that follow go straight to the catalogue."""
        if time.monotonic() < self._down_until:
            raise requests.ConnectionError("Gutendex did not answer a moment ago")
        try:
            return ask()
        except requests.RequestException:
            self._down_until = time.monotonic() + GUTENDEX_RETRY_AFTER
            raise

    def _from_catalog(self, read):
        """What the offline catalogue answers, or `None` when it cannot."""
        if self.catalog is None:
            return None
        try:
            return read(self.catalog)
        except (requests.RequestException, OSError, ValueError):
            return None

    def _query_cache_path(self, url: str, params: Optional[dict]) -> Optional[Path]:
        """One file per distinct request. Every parameter is part of the key, so
        `search=stoicism` and `topic=stoicism` — the two fronts `discover` asks —
        never collide, and neither do two pages of the same paged result."""
        if not self.cache_dir:
            return None
        request = json.dumps({"url": url, "params": params or {}},
                             sort_keys=True, ensure_ascii=False)
        digest = hashlib.sha256(request.encode("utf-8")).hexdigest()
        return self.cache_dir / QUERY_CACHE_DIR / f"{digest}.json"

    def _get_json_cached(self, url: str, params: Optional[dict] = None,
                         refresh: bool = False) -> dict:
        """A list query, served from disk once it has been asked before.

        The list endpoint is the slow one — seconds per call, and `discover`
        makes two of them per term. Unlike a book's metadata the catalogue does
        grow, so an entry never expires but `refresh=True` rewrites it.
        """
        cache = self._query_cache_path(url, params)
        if cache and not refresh and cache.exists():
            try:
                return json.loads(cache.read_text(encoding="utf-8"))["response"]
            except (ValueError, KeyError, OSError):
                pass  # a half-written file refetches instead of poisoning every call
        data = self._ask_gutendex(lambda: self._get_json(url, params))
        if cache:
            cache.parent.mkdir(parents=True, exist_ok=True)
            cache.write_text(json.dumps({
                "url": url,
                "params": params or {},
                "fetched_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                "response": data,
            }, ensure_ascii=False), encoding="utf-8")
        return data

    # ---- BookSource protocol -----------------------------------------------

    def fetch_metadata(self, book_id: int) -> Dict[str, Any]:
        """Raw Gutendex API JSON for one book (bibliographic fields).

        Cached beside the HTML: the metadata of a public-domain book does not
        change, and Gutendex is not always up. A reingest reads both from disk.
        """
        cache = self.cache_dir / f"{int(book_id)}.json" if self.cache_dir else None
        if cache and cache.exists():
            return json.loads(cache.read_text(encoding="utf-8"))
        try:
            data = self._ask_gutendex(
                lambda: self._get_json(f"{self.api_url}/{int(book_id)}"))
        except requests.RequestException:
            # Not cached: the catalogue row is poorer than Gutendex's.
            row = self._from_catalog(lambda catalog: catalog.book(book_id))
            if row is None:
                raise
            return row
        if cache:
            cache.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        return data

    def fetch_html(self, book_id: int) -> str:
        """Cached-first HTML body: `.cache_gutendex/{id}-h.html`, else ZIP -> HTM fallback."""
        html, _url = self.fetch_html_with_source(book_id)
        return html

    # ---- extras beyond the protocol ----------------------------------------

    def fetch_html_with_source(self, book_id: int,
                               formats: Optional[Dict[str, str]] = None) -> Tuple[str, str]:
        cache = self.cache_dir / f"{book_id}-h.html" if self.cache_dir else None
        if cache and cache.exists():
            return cache.read_text(encoding="utf-8"), f"cache://{cache}"
        if formats is None:
            try:
                formats = self.fetch_metadata(book_id).get("formats", {})
            except Exception:
                formats = {}
        attempts: List[Tuple[str, bool]] = []
        for mime, url in formats.items():
            if mime.lower().startswith("text/html"):
                attempts.append((url, url.endswith(".zip")))
        attempts.extend([
            (ZIP_URL.format(id=book_id), True),
            (HTM_URL.format(id=book_id), False),
        ])
        attempts.extend(mirror_html_urls(book_id))
        attempts = list(dict.fromkeys(attempts))
        errors: List[str] = []
        for url, is_zip in attempts:
            try:
                resp = self.session.get(url, timeout=(CONNECT_TIMEOUT, self.timeout))
                resp.raise_for_status()
                html = (extract_html_from_zip(resp.content) if is_zip
                        else decode_html(resp.content))
                if cache:
                    cache.write_text(html, encoding="utf-8")
                return html, url
            except Exception as error:                         # noqa: BLE001
                errors.append(f"{url} -> {error}")
        raise RuntimeError("HTML unavailable:\n  " + "\n  ".join(errors))

    def search(self, term: str = "", language: Optional[str] = None,
              topic: Optional[str] = None,
              refresh: bool = False) -> Dict[str, Any]:
        """One page, whole, as Gutendex answered it (title/author via `term`,
        subject/shelf via `topic`).

        The envelope is returned rather than just `results`, because `count`
        and `next` are how a caller learns there is more without paying for
        another request. There is no page-size parameter to pass on — a list
        response carries up to 32 results and that is fixed — so the old
        `limit` was a truncation applied here, after the page had already been
        fetched. It is gone: nothing paid for is discarded, and `next` is
        reported rather than followed. `refresh=True` re-asks Gutendex.
        """
        params: Dict[str, Any] = {}
        if term:
            params["search"] = term
        if language:
            params["languages"] = language
        if topic:
            params["topic"] = topic
        try:
            return self._get_json_cached(self.api_url, params=params, refresh=refresh)
        except requests.RequestException:
            answer = self._from_catalog(
                lambda catalog: catalog.search(term, language=language, topic=topic))
            if answer is None:
                raise
            return answer

    def search_one(self, term: str, language: Optional[str] = None,
                   refresh: bool = False) -> dict:
        """First search result for a free-text reference. Raises `LookupError` if none."""
        results = self.search(term, language=language,
                              refresh=refresh).get("results", [])
        if not results:
            raise LookupError(f"nothing found for {term!r}")
        return results[0]

    def resolve_id(self, reference: Any, language: Optional[str] = None,
                   refresh: bool = False) -> int:
        """Numeric id as-is; a search term resolves to its top result's id."""
        if isinstance(reference, int) or str(reference).strip().isdigit():
            return int(reference)
        return self.search_one(str(reference), language=language, refresh=refresh)["id"]

    def discover(self, term: str, language: Optional[str] = None,
                 refresh: bool = False) -> Dict[str, Any]:
        """Search in two fronts (search and topic) and merge by id.

        `search` matches author and title; `topic` matches subject and shelf. A thematic
        term like "stoic philosophy" only appears via the latter.

        Two requests, one per front, and every row they returned. `fronts`
        carries each front's `count` and `next` — what a caller used to learn
        by asking for a bigger `limit` and paying for another page.
        """
        found: dict[int, dict] = {}
        fronts: Dict[str, Any] = {}
        for param in ("search", "topic"):
            answer = self.search(
                term if param == "search" else "",
                language=language,
                topic=term if param == "topic" else None,
                refresh=refresh,
            )
            fronts[param] = {"count": answer.get("count", 0),
                             "next": answer.get("next")}
            for item in answer.get("results", []):
                found.setdefault(item["id"], item)

        ordered = sorted(
            found.values(), key=lambda d: d.get("download_count", 0), reverse=True
        )
        return {"results": ordered, "fronts": fronts}
