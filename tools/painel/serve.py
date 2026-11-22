"""The painel: a local dashboard over `acervo-api`, plus the proxy it needs.

The API sends no CORS headers, so a page served from another origin cannot
call it. This server serves the static dashboard and forwards `/api/<path>`
to an `acervo-api` chosen per request — stdlib only (`http.server`,
`urllib`), so it runs from the project's venv without adding anything.

Choosing the upstream
    The page names the API it wants in the `X-Acervo-Upstream` header, or —
    for `EventSource`, which cannot set headers — in the `__upstream` query
    parameter, which is stripped before forwarding. Only loopback hosts are
    accepted (`127.0.0.1`, `localhost`, `::1`): this is a dashboard for the
    APIs on this machine, never an open relay.

Read-only acervos
    The dashboard hides every mutating control on a read-only version (1.0.1,
    the acervo the forge reads). The proxy enforces the same rule on its own:
    before forwarding anything other than GET/HEAD it asks the upstream's
    `/health` which version it serves, and refuses with 403 when that version
    is read-only — or with 503 when it cannot tell, failing closed.

Streaming
    A `text/event-stream` answer (`GET /jobs/{id}/events`) is relayed line by
    line and flushed as it arrives, never buffered.

Usage:
    .venv/Scripts/python.exe tools/painel/serve.py [--port 8090]
        [--upstream http://127.0.0.1:8000] [--read-only-version 1.0.1]
"""
from __future__ import annotations

import argparse
import json
import mimetypes
import socket
import sys
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qsl, urlencode, urlsplit

STATIC_DIR = Path(__file__).resolve().parent / "static"
API_PREFIX = "/api/"
UPSTREAM_HEADER = "X-Acervo-Upstream"
UPSTREAM_PARAM = "__upstream"
LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})
DEFAULT_UPSTREAM = "http://127.0.0.1:8000"
DEFAULT_READ_ONLY = ("1.0.1",)
SAFE_METHODS = frozenset({"GET", "HEAD"})

# Request headers worth passing on. Everything else (cookies, the browser's
# Origin, hop-by-hop headers) stays here.
FORWARDED_REQUEST_HEADERS = ("Accept", "Content-Type", "Last-Event-ID")
# Response headers worth passing back. Content-Length is recomputed.
FORWARDED_RESPONSE_HEADERS = ("Content-Type", "Cache-Control", "Location")

# A normal request may legitimately be slow: the first `rerank=true` loads a
# 2GB model, `/discover` waits on Gutendex. An SSE stream heartbeats every 15s,
# so a read that stays silent for longer than this means the upstream is gone.
REQUEST_TIMEOUT = 300.0
STREAM_TIMEOUT = 60.0
HEALTH_TIMEOUT = 10.0


class UpstreamError(ValueError):
    """The requested upstream is not one this proxy will talk to."""


def normalise_upstream(raw: str) -> str:
    """`scheme://host[:port]` for a loopback API, or `UpstreamError`.

    Accepts `http://127.0.0.1:8001`, `http://localhost:8001/` and
    `http://[::1]:8001`; refuses another host, credentials, a path, a query or
    a fragment — the upstream is a server, and the path comes from the
    request.
    """
    value = (raw or "").strip()
    if not value:
        raise UpstreamError("no upstream given")
    parts = urlsplit(value)
    if parts.scheme not in ("http", "https"):
        raise UpstreamError(f"upstream must be http(s), got {value!r}")
    if parts.username is not None or parts.password is not None:
        raise UpstreamError("upstream must not carry credentials")
    if parts.path not in ("", "/") or parts.query or parts.fragment:
        raise UpstreamError(f"upstream must be just scheme://host:port, got {value!r}")
    host = (parts.hostname or "").lower()
    if host not in LOOPBACK_HOSTS:
        raise UpstreamError(f"upstream host must be loopback, got {host!r}")
    try:
        port = parts.port
    except ValueError as error:
        raise UpstreamError(f"bad port in {value!r}") from error
    netloc = f"[{host}]" if ":" in host else host
    if port is not None:
        netloc = f"{netloc}:{port}"
    return f"{parts.scheme}://{netloc}"


def select_upstream(header: str | None, query: str, default: str) -> str:
    """The upstream for one request: header, then query parameter, then the
    server's default. Each candidate is validated; a bad one is an error, not
    a silent fallback to the default (that would send a mutation to the wrong
    acervo)."""
    if header:
        return normalise_upstream(header)
    for key, value in parse_qsl(query, keep_blank_values=True):
        if key == UPSTREAM_PARAM:
            return normalise_upstream(value)
    return normalise_upstream(default)


def strip_upstream_param(query: str) -> str:
    """The query string with `__upstream` removed, everything else in order."""
    pairs = [(key, value) for key, value in parse_qsl(query, keep_blank_values=True)
             if key != UPSTREAM_PARAM]
    return urlencode(pairs, doseq=True)


def upstream_url(upstream: str, request_path: str) -> str:
    """Map `/api/<path>?<query>` to `<upstream>/<path>?<query>`.

    Raises `ValueError` for a path outside `/api/`. Repeated leading slashes
    are collapsed so the result always names the upstream's own host.
    """
    parts = urlsplit(request_path)
    if not (parts.path == API_PREFIX.rstrip("/") or parts.path.startswith(API_PREFIX)):
        raise ValueError(f"not an API path: {request_path!r}")
    path = "/" + parts.path[len(API_PREFIX):].lstrip("/")
    query = strip_upstream_param(parts.query)
    return f"{upstream}{path}" + (f"?{query}" if query else "")


def is_event_stream(content_type: str | None) -> bool:
    return (content_type or "").split(";")[0].strip().lower() == "text/event-stream"


def version_of(health: dict) -> str | None:
    acervo = health.get("acervo") if isinstance(health, dict) else None
    version = acervo.get("version") if isinstance(acervo, dict) else None
    return version if isinstance(version, str) else None


@dataclass
class MutationGuard:
    """Decides whether a mutating request may reach an upstream.

    `fetch_health(upstream) -> dict` is injected so tests drive it without a
    network.
    """
    read_only_versions: frozenset[str] = field(
        default_factory=lambda: frozenset(DEFAULT_READ_ONLY))
    fetch_health: object = None

    def check(self, method: str, upstream: str) -> tuple[int, str] | None:
        """None when allowed; otherwise `(status, reason)` to answer with."""
        if method.upper() in SAFE_METHODS:
            return None
        try:
            health = self.fetch_health(upstream)
        except Exception as error:                                 # noqa: BLE001
            return 503, (f"could not read {upstream}/health to check the acervo "
                         f"version ({error}); refusing {method} to be safe")
        version = version_of(health)
        if version is None:
            return 503, (f"{upstream}/health did not report acervo.version; "
                         f"refusing {method} to be safe")
        if version in self.read_only_versions:
            return 403, (f"acervo {version} at {upstream} is read-only in the "
                         f"painel; {method} refused")
        return None


def fetch_health(upstream: str) -> dict:
    """`GET <upstream>/health`. A 503 still carries the JSON body."""
    request = urllib.request.Request(f"{upstream}/health",
                                     headers={"Accept": "application/json"})
    try:
        with urllib.request.urlopen(request, timeout=HEALTH_TIMEOUT) as response:
            return json.loads(response.read() or b"{}")
    except urllib.error.HTTPError as error:
        return json.loads(error.read() or b"{}")


class PainelHandler(SimpleHTTPRequestHandler):
    """Static files from `STATIC_DIR`; `/api/...` proxied upstream."""

    server_version = "painel/1.0"
    # Set by `make_server`.
    default_upstream: str = DEFAULT_UPSTREAM
    guard: MutationGuard = MutationGuard(fetch_health=fetch_health)

    extensions_map = {
        **SimpleHTTPRequestHandler.extensions_map,
        # Windows reads MIME types from the registry, where `.js` is sometimes
        # `text/plain` — and a browser refuses a module served as that.
        ".js": "text/javascript; charset=utf-8",
        ".mjs": "text/javascript; charset=utf-8",
        ".css": "text/css; charset=utf-8",
        ".html": "text/html; charset=utf-8",
        ".svg": "image/svg+xml",
        ".json": "application/json",
    }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, directory=str(STATIC_DIR), **kwargs)

    # -- routing ------------------------------------------------------------

    def _is_api(self) -> bool:
        path = urlsplit(self.path).path
        return path == API_PREFIX.rstrip("/") or path.startswith(API_PREFIX)

    def do_GET(self):                                              # noqa: N802
        if self._is_api():
            return self._proxy("GET")
        if urlsplit(self.path).path == "/favicon.ico":
            # The page declares its icon inline; browsers still ask for this.
            self.send_response(204)
            self.end_headers()
            return None
        return super().do_GET()

    def do_HEAD(self):                                             # noqa: N802
        if self._is_api():
            return self._proxy("HEAD")
        return super().do_HEAD()

    def do_POST(self):                                             # noqa: N802
        return self._api_only("POST")

    def do_DELETE(self):                                           # noqa: N802
        return self._api_only("DELETE")

    def do_PUT(self):                                              # noqa: N802
        return self._api_only("PUT")

    def do_PATCH(self):                                            # noqa: N802
        return self._api_only("PATCH")

    def _api_only(self, method: str):
        if not self._is_api():
            return self._json(405, {"detail": f"{method} only under {API_PREFIX}"})
        return self._proxy(method)

    def end_headers(self):
        # A local tool under active development: never serve a stale page.
        if not self._is_api():
            self.send_header("Cache-Control", "no-store")
        super().end_headers()

    # -- proxy --------------------------------------------------------------

    def _proxy(self, method: str):
        query = urlsplit(self.path).query
        try:
            upstream = select_upstream(self.headers.get(UPSTREAM_HEADER), query,
                                       self.default_upstream)
            target = upstream_url(upstream, self.path)
        except ValueError as error:
            return self._json(400, {"detail": str(error)})

        refusal = self.guard.check(method, upstream)
        if refusal is not None:
            status, reason = refusal
            return self._json(status, {"detail": reason, "painel": "refused"})

        length = int(self.headers.get("Content-Length") or 0)
        body = self.rfile.read(length) if length else None
        headers = {name: self.headers[name] for name in FORWARDED_REQUEST_HEADERS
                   if self.headers.get(name)}
        request = urllib.request.Request(target, data=body, method=method,
                                         headers=headers)
        streaming = "text/event-stream" in (self.headers.get("Accept") or "")
        timeout = STREAM_TIMEOUT if streaming else REQUEST_TIMEOUT
        try:
            response = urllib.request.urlopen(request, timeout=timeout)
        except urllib.error.HTTPError as error:
            # 4xx/5xx from the API are answers, not proxy failures: relay them
            # (the 503 of an all-strategies-failed search included).
            with error:
                return self._relay(error.code, error.headers, error.read())
        except (urllib.error.URLError, socket.timeout, ConnectionError) as error:
            reason = getattr(error, "reason", error)
            return self._json(502, {"detail": f"upstream {upstream} unreachable: "
                                              f"{reason}", "painel": "unreachable"})

        with response:
            if is_event_stream(response.headers.get("Content-Type")):
                return self._stream(response)
            return self._relay(response.status, response.headers, response.read())

    def _relay(self, status: int, headers, body: bytes):
        self.send_response(status)
        for name in FORWARDED_RESPONSE_HEADERS:
            if headers.get(name):
                self.send_header(name, headers[name])
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def _stream(self, response):
        """Relay an SSE stream as it arrives. HTTP/1.0 and no Content-Length:
        the stream ends when the connection does."""
        self.send_response(response.status)
        self.send_header("Content-Type", response.headers.get("Content-Type"))
        self.send_header("Cache-Control", "no-cache")
        self.send_header("X-Accel-Buffering", "no")
        self.end_headers()
        self.wfile.flush()
        try:
            while True:
                line = response.readline()
                if not line:
                    break
                self.wfile.write(line)
                # Flush on every line: SSE frames end in a blank line, and a
                # buffered frame is a frame the browser never sees in time.
                self.wfile.flush()
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            pass                                  # the browser closed the tab
        except (socket.timeout, TimeoutError):
            pass                                  # upstream went silent
        self.close_connection = True

    def _json(self, status: int, payload: dict):
        body = json.dumps(payload).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def log_message(self, format, *args):                          # noqa: A002
        sys.stderr.write(f"[painel] {self.address_string()} {format % args}\n")


def make_server(port: int, default_upstream: str = DEFAULT_UPSTREAM,
                read_only_versions=DEFAULT_READ_ONLY,
                host: str = "127.0.0.1") -> ThreadingHTTPServer:
    """A threaded server: an open SSE stream must not block other requests."""
    handler = type("ConfiguredPainelHandler", (PainelHandler,), {
        "default_upstream": normalise_upstream(default_upstream),
        "guard": MutationGuard(read_only_versions=frozenset(read_only_versions),
                               fetch_health=fetch_health),
    })
    server = ThreadingHTTPServer((host, port), handler)
    server.daemon_threads = True
    return server


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Painel do acervo (dashboard + proxy).")
    parser.add_argument("--port", type=int, default=8090)
    parser.add_argument("--upstream", default=DEFAULT_UPSTREAM,
                        help="API used when a request names none.")
    parser.add_argument("--read-only-version", action="append", dest="read_only",
                        help="Acervo version refused any mutation (repeatable; "
                             "default 1.0.1).")
    args = parser.parse_args(argv)
    mimetypes.init()
    server = make_server(args.port, args.upstream,
                         tuple(args.read_only or DEFAULT_READ_ONLY))
    print(f"painel: http://127.0.0.1:{args.port}/  (default upstream "
          f"{args.upstream}; read-only: {', '.join(args.read_only or DEFAULT_READ_ONLY)})",
          flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
