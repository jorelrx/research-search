"""Gutendex client: API paging, disk cache (`.cache_gutendex/`), ZIP->HTM fallback.

`GutendexSource` only fetches raw bytes/JSON; it parses nothing. Parsing is
`GutenbergParser`'s job (`infrastructure/parsing/gutenberg_parser.py`), invoked by
`application.parsing.parse_document.ParseDocument`.
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import requests

from infrastructure.parsing.html_utils import extract_html_from_zip

API_URL = "https://gutendex.com/books"
ZIP_URL = "https://www.gutenberg.org/cache/epub/{id}/pg{id}-h.zip"
HTM_URL = "https://www.gutenberg.org/files/{id}/{id}-h/{id}-h.htm"
USER_AGENT = "acervo/2.0 (research script; contact: your-email@example.com)"
TIMEOUT = 600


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

    def _get_json(self, url: str, params: Optional[dict] = None) -> dict:
        resp = self.session.get(url, params=params, timeout=self.timeout)
        resp.raise_for_status()
        return resp.json()

    # ---- BookSource protocol -----------------------------------------------

    def fetch_metadata(self, book_id: int) -> Dict[str, Any]:
        """Raw Gutendex API JSON for one book (bibliographic fields).

        Cached beside the HTML: the metadata of a public-domain book does not
        change, and Gutendex is not always up. A reingest reads both from disk.
        """
        cache = self.cache_dir / f"{int(book_id)}.json" if self.cache_dir else None
        if cache and cache.exists():
            return json.loads(cache.read_text(encoding="utf-8"))
        data = self._get_json(f"{self.api_url}/{int(book_id)}")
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
        errors: List[str] = []
        for url, is_zip in attempts:
            try:
                resp = self.session.get(url, timeout=self.timeout)
                resp.raise_for_status()
                html = extract_html_from_zip(resp.content) if is_zip else resp.text
                if cache:
                    cache.write_text(html, encoding="utf-8")
                return html, url
            except Exception as error:                         # noqa: BLE001
                errors.append(f"{url} -> {error}")
        raise RuntimeError("HTML unavailable:\n  " + "\n  ".join(errors))

    def search(self, term: str = "", language: Optional[str] = None,
              topic: Optional[str] = None, limit: int = 5) -> List[dict]:
        """Raw search results (title/author via `term`, subject/shelf via `topic`)."""
        params: Dict[str, Any] = {}
        if term:
            params["search"] = term
        if language:
            params["languages"] = language
        if topic:
            params["topic"] = topic
        raw: List[dict] = []
        url: Optional[str] = self.api_url
        while url and len(raw) < limit:
            data = self._get_json(url, params=params if url == self.api_url else None)
            raw.extend(data.get("results", []))
            url = data.get("next")
            params = {}
        return raw[:limit]

    def search_one(self, term: str, language: Optional[str] = None) -> dict:
        """First search result for a free-text reference. Raises `LookupError` if none."""
        results = self.search(term, language=language, limit=1)
        if not results:
            raise LookupError(f"nothing found for {term!r}")
        return results[0]

    def resolve_id(self, reference: Any, language: Optional[str] = None) -> int:
        """Numeric id as-is; a search term resolves to its top result's id."""
        if isinstance(reference, int) or str(reference).strip().isdigit():
            return int(reference)
        return self.search_one(str(reference), language=language)["id"]

    def discover(self, term: str, language: Optional[str] = None, limit: int = 10) -> list[dict]:
        """Search in two fronts (search and topic) and merge by id.

        `search` matches author and title; `topic` matches subject and shelf. A thematic
        term like "stoic philosophy" only appears via the latter.
        """
        found: dict[int, dict] = {}
        for param in ("search", "topic"):
            raw = self.search(
                term if param == "search" else "",
                language=language,
                topic=term if param == "topic" else None,
                limit=limit,
            )
            for item in raw:
                found.setdefault(item["id"], item)

        ordered = sorted(
            found.values(), key=lambda d: d.get("download_count", 0), reverse=True
        )
        return ordered[:limit]
