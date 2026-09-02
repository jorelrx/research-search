"""HTTP client for `acervo-api`.

Grown from `agent_client.py` (commit d0888a2), kept on stdlib so the agent's
only third-party dependency is the LLM SDK. `base` is a parameter rather than
a module constant because the test acervo answers on 8000 while the main one
answers on 8000.
"""
from __future__ import annotations

import json
import urllib.error
import urllib.parse
import urllib.request
from typing import Any


class AcervoError(Exception):
    """Any non-2xx answer from the API, carrying the server's own detail."""

    def __init__(self, status: int, detail: str) -> None:
        super().__init__(f"{status}: {detail}")
        self.status = status
        self.detail = detail


class AcervoUnavailable(AcervoError):
    """The store itself is broken, not merely lacking coverage.

    Two causes raise this: a 503 from `GET /search` (every strategy warned
    and nothing came back), and a failure to reach the API at all — refused
    connection, DNS failure, or a timeout that `urllib` itself wraps in
    `URLError` (connecting, or waiting for the response to start) — `status`
    is 0, `detail` names the reason. A timeout raised while *reading* an
    already-started response body (`response.read()`, inside `_send`'s
    `with` block) is a bare `TimeoutError` that `urllib` does not wrap, so it
    is not covered here — it reaches `Toolbox.call`'s generic exception
    handler instead, an `AcervoError`/`AcervoUnavailable` distinction not
    applying to it. Distinct from an empty 200 on purpose. An empty 200 says
    something about the acervo's *coverage*; both of these say something
    about its *health*, and only the latter should make the agent stop
    asking.
    """


class Acervo:
    def __init__(self, base: str = "http://127.0.0.1:8000",
                 timeout: int = 600) -> None:
        self.base = base.rstrip("/")
        self.timeout = timeout
        self._open = urllib.request.urlopen

    # -- transport ---------------------------------------------------------

    def _url(self, path: str, params: dict[str, Any] | None = None) -> str:
        url = self.base + path
        if not params:
            return url
        pairs: list[tuple[str, str]] = []
        for key, value in params.items():
            if value is None:
                continue
            if isinstance(value, bool):
                pairs.append((key, "true" if value else "false"))
            elif isinstance(value, (list, tuple)):
                pairs.extend((key, str(item)) for item in value)
            else:
                pairs.append((key, str(value)))
        if not pairs:
            return url
        return url + "?" + urllib.parse.urlencode(pairs, quote_via=urllib.parse.quote)

    def _send(self, request: urllib.request.Request) -> dict:
        try:
            with self._open(request, timeout=self.timeout) as response:
                body = response.read().decode("utf-8")
        except urllib.error.HTTPError as error:
            detail = _detail_of(error)
            if error.code == 503:
                raise AcervoUnavailable(503, detail) from error
            raise AcervoError(error.code, detail) from error
        except urllib.error.URLError as error:
            # Unreachable is unavailable, same as a 503: it is the most
            # common way the acervo is down, and the agent's streak of
            # unavailable calls must rise for it same as for a 503.
            raise AcervoUnavailable(
                0, f"cannot reach {self.base}: {error.reason}") from error
        return json.loads(body) if body else {}

    def _get(self, path: str, params: dict[str, Any] | None = None) -> dict:
        request = urllib.request.Request(
            self._url(path, params), headers={"Accept": "application/json"})
        return self._send(request)

    def _post(self, path: str, body: dict | None = None,
              params: dict[str, Any] | None = None) -> dict:
        request = urllib.request.Request(
            self._url(path, params),
            data=json.dumps(body or {}).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST")
        return self._send(request)

    def _delete(self, path: str) -> dict:
        request = urllib.request.Request(
            self._url(path), headers={"Accept": "application/json"},
            method="DELETE")
        return self._send(request)

    # -- read --------------------------------------------------------------

    def search(self, q: str, **kw: Any) -> dict:
        return self._get("/search", {"q": q, **kw})

    def search_books(self, q: str, **kw: Any) -> dict:
        return self._get("/books/search", {"q": q, **kw})

    def search_divisions(self, q: str, **kw: Any) -> dict:
        return self._get("/divisions/search", {"q": q, **kw})

    def list_books(self) -> dict:
        return self._get("/books")

    def get_book(self, book_id: int) -> dict:
        return self._get(f"/books/{book_id}")

    def get_fragment(self, book_id: int, path: str, radius: int = 1) -> dict:
        return self._get(f"/books/{book_id}/fragments/{path}", {"radius": radius})

    def discover(self, q: str, limit: int = 10) -> dict:
        return self._get("/discover", {"q": q, "limit": limit})

    def parse_book(self, book_id: int, tree: bool = False) -> dict:
        return self._get(f"/books/{book_id}/parse", {"tree": tree})

    def job_status(self, job_id: str) -> dict:
        return self._get(f"/jobs/{job_id}")

    # -- write -------------------------------------------------------------

    def ingest(self, book_id: int, reingest: bool = False) -> dict:
        return self._post(f"/books/{book_id}/ingest", {"reingest": reingest})

    def reindex(self, book_id: int) -> dict:
        return self._post(f"/books/{book_id}/reindex")

    def delete_book(self, book_id: int) -> dict:
        return self._delete(f"/books/{book_id}")


def _detail_of(error: urllib.error.HTTPError) -> str:
    """FastAPI puts the message in `detail`; anything else is returned raw."""
    try:
        body = error.read().decode("utf-8")
    except Exception:
        return error.reason or ""
    try:
        return str(json.loads(body).get("detail", body))
    except Exception:
        return body
