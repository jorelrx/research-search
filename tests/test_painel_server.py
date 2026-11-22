"""The painel proxy's pure logic, plus one end-to-end run against a fake
upstream on localhost — no real acervo-api is touched."""
from __future__ import annotations

import json
import threading
import urllib.error
import urllib.parse
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from painel import serve
from painel.serve import (
    MutationGuard, UpstreamError, is_event_stream, normalise_upstream,
    select_upstream, strip_upstream_param, upstream_url, version_of,
)


# -- upstream validation ------------------------------------------------------

@pytest.mark.parametrize("raw, expected", [
    ("http://127.0.0.1:8001", "http://127.0.0.1:8001"),
    ("http://127.0.0.1:8001/", "http://127.0.0.1:8001"),
    ("  http://LOCALHOST:8000 ", "http://localhost:8000"),
    ("http://[::1]:8001", "http://[::1]:8001"),
    ("https://127.0.0.1", "https://127.0.0.1"),
])
def test_loopback_upstreams_are_accepted(raw, expected):
    assert normalise_upstream(raw) == expected


@pytest.mark.parametrize("raw", [
    "",
    "127.0.0.1:8001",                       # no scheme
    "ftp://127.0.0.1:8001",
    "http://example.com:8001",
    "http://10.0.0.5:8001",
    "http://127.0.0.1.example.com",
    "http://user:pw@127.0.0.1:8001",
    "http://127.0.0.1:8001/health",        # a path is the request's, not the upstream's
    "http://127.0.0.1:8001?x=1",
    "http://127.0.0.1:notaport",
])
def test_anything_else_is_refused(raw):
    with pytest.raises(UpstreamError):
        normalise_upstream(raw)


def test_header_wins_over_query_and_default():
    chosen = select_upstream("http://127.0.0.1:8001",
                             "__upstream=http%3A%2F%2F127.0.0.1%3A8002",
                             "http://127.0.0.1:8000")
    assert chosen == "http://127.0.0.1:8001"


def test_query_parameter_is_used_without_header():
    chosen = select_upstream(None, "q=x&__upstream=http%3A%2F%2Flocalhost%3A8001",
                             "http://127.0.0.1:8000")
    assert chosen == "http://localhost:8001"


def test_default_is_used_when_nothing_is_named():
    assert select_upstream(None, "q=x", "http://127.0.0.1:8000") == \
        "http://127.0.0.1:8000"


def test_a_bad_choice_is_an_error_not_a_fallback_to_the_default():
    with pytest.raises(UpstreamError):
        select_upstream("http://evil.example:80", "", "http://127.0.0.1:8000")
    with pytest.raises(UpstreamError):
        select_upstream(None, "__upstream=http%3A%2F%2Fevil.example", "http://127.0.0.1:8000")


# -- path mapping -------------------------------------------------------------

def test_api_path_maps_onto_the_upstream_keeping_the_query():
    url = upstream_url("http://127.0.0.1:8001",
                       "/api/search?q=o+que+%C3%A9&book=11&book=12&__upstream=x")
    assert url == "http://127.0.0.1:8001/search?q=o+que+%C3%A9&book=11&book=12"


def test_fragment_paths_survive_unchanged():
    url = upstream_url("http://127.0.0.1:8000", "/api/books/4280/fragments/5.36.f1?radius=2")
    assert url == "http://127.0.0.1:8000/books/4280/fragments/5.36.f1?radius=2"


def test_bare_api_prefix_maps_to_root():
    assert upstream_url("http://127.0.0.1:8000", "/api") == "http://127.0.0.1:8000/"


def test_leading_slashes_cannot_change_the_host():
    url = upstream_url("http://127.0.0.1:8000", "/api//evil.example/x")
    assert url == "http://127.0.0.1:8000/evil.example/x"
    assert urllib.parse.urlsplit(url).hostname == "127.0.0.1"


def test_non_api_path_is_refused():
    with pytest.raises(ValueError):
        upstream_url("http://127.0.0.1:8000", "/index.html")
    with pytest.raises(ValueError):
        upstream_url("http://127.0.0.1:8000", "/apix/health")


def test_strip_upstream_param_keeps_everything_else_in_order():
    assert strip_upstream_param("a=1&__upstream=x&b=2&a=3") == "a=1&b=2&a=3"
    assert strip_upstream_param("") == ""


def test_event_stream_detection():
    assert is_event_stream("text/event-stream; charset=utf-8")
    assert is_event_stream("Text/Event-Stream")
    assert not is_event_stream("application/json")
    assert not is_event_stream(None)


# -- the mutation guard -------------------------------------------------------

def _health(version):
    return {"acervo": {"version": version}}


def test_version_of_reads_the_health_payload():
    assert version_of(_health("1.1.0")) == "1.1.0"
    assert version_of({}) is None
    assert version_of({"acervo": "1.0.1"}) is None


def test_safe_methods_never_ask_for_health():
    def boom(upstream):
        raise AssertionError("GET must not trigger a health check")
    guard = MutationGuard(fetch_health=boom)
    assert guard.check("GET", "http://127.0.0.1:8000") is None
    assert guard.check("head", "http://127.0.0.1:8000") is None


@pytest.mark.parametrize("method", ["POST", "DELETE", "PUT", "PATCH"])
def test_mutations_on_the_read_only_version_are_refused(method):
    guard = MutationGuard(fetch_health=lambda upstream: _health("1.0.1"))
    status, reason = guard.check(method, "http://127.0.0.1:8000")
    assert status == 403
    assert "1.0.1" in reason


def test_mutations_on_another_version_pass():
    guard = MutationGuard(fetch_health=lambda upstream: _health("1.1.0"))
    assert guard.check("POST", "http://127.0.0.1:8001") is None


def test_read_only_versions_are_configurable():
    guard = MutationGuard(read_only_versions=frozenset({"1.1.0"}),
                          fetch_health=lambda upstream: _health("1.1.0"))
    assert guard.check("DELETE", "http://127.0.0.1:8001")[0] == 403


def test_guard_fails_closed_when_health_is_unreadable():
    def unreachable(upstream):
        raise OSError("connection refused")
    assert MutationGuard(fetch_health=unreachable).check(
        "POST", "http://127.0.0.1:8001")[0] == 503
    assert MutationGuard(fetch_health=lambda upstream: {}).check(
        "POST", "http://127.0.0.1:8001")[0] == 503


# -- end to end, against a fake upstream on localhost -------------------------

class _FakeApi(BaseHTTPRequestHandler):
    """Answers like a tiny acervo-api. Version set per server."""

    version = "1.1.0"
    seen: list = []

    def _send(self, status, payload, content_type="application/json"):
        body = payload if isinstance(payload, bytes) else json.dumps(payload).encode()
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):                                              # noqa: N802
        self.seen.append(("GET", self.path, None))
        if self.path == "/health":
            return self._send(200, {"acervo": {"version": self.version}})
        if self.path.startswith("/jobs/abc/events"):
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.end_headers()
            for n in range(3):
                self.wfile.write(f"event: progress\ndata: {{\"done\": {n}}}\n\n".encode())
                self.wfile.flush()
            return None
        if self.path.startswith("/search"):
            return self._send(503, {"passages": [], "warnings": ["dense: down"]})
        return self._send(200, {"path": self.path})

    def do_POST(self):                                             # noqa: N802
        length = int(self.headers.get("Content-Length") or 0)
        body = self.rfile.read(length).decode() if length else None
        self.seen.append(("POST", self.path, body))
        return self._send(202, {"job_id": "abc", "state": "queued"})

    def log_message(self, *args):
        pass


@pytest.fixture
def stack():
    """A fake API (version settable) and the painel in front of it."""
    api_handler = type("Api", (_FakeApi,), {"seen": [], "version": "1.1.0"})
    api = ThreadingHTTPServer(("127.0.0.1", 0), api_handler)
    painel = serve.make_server(0, default_upstream=f"http://127.0.0.1:{api.server_port}")
    for server in (api, painel):
        threading.Thread(target=server.serve_forever, daemon=True).start()
    yield api_handler, f"http://127.0.0.1:{api.server_port}", \
        f"http://127.0.0.1:{painel.server_port}"
    for server in (api, painel):
        server.shutdown()
        server.server_close()


def _call(url, method="GET", body=None, headers=None):
    data = json.dumps(body).encode() if body is not None else None
    request = urllib.request.Request(url, data=data, method=method,
                                     headers={"Content-Type": "application/json",
                                              **(headers or {})})
    try:
        with urllib.request.urlopen(request, timeout=10) as response:
            return response.status, response.headers, response.read()
    except urllib.error.HTTPError as error:
        return error.code, error.headers, error.read()


def test_get_is_proxied_with_the_path_and_query(stack):
    api, upstream, painel = stack
    status, _, body = _call(f"{painel}/api/books/11/fragments/1.f1?radius=2",
                            headers={serve.UPSTREAM_HEADER: upstream})
    assert status == 200
    assert json.loads(body) == {"path": "/books/11/fragments/1.f1?radius=2"}


def test_upstream_errors_are_relayed_with_their_status(stack):
    _, upstream, painel = stack
    status, _, body = _call(f"{painel}/api/search?q=x",
                            headers={serve.UPSTREAM_HEADER: upstream})
    assert status == 503
    assert json.loads(body)["warnings"] == ["dense: down"]


def test_a_non_loopback_upstream_is_a_400(stack):
    _, _, painel = stack
    status, _, _ = _call(f"{painel}/api/health",
                         headers={serve.UPSTREAM_HEADER: "http://example.com"})
    assert status == 400


def test_post_reaches_a_writable_version_with_its_body(stack):
    api, upstream, painel = stack
    status, _, body = _call(f"{painel}/api/books/11/ingest", method="POST",
                            body={"reingest": True},
                            headers={serve.UPSTREAM_HEADER: upstream})
    assert status == 202
    assert ("POST", "/books/11/ingest", '{"reingest": true}') in api.seen


def test_post_to_the_read_only_version_never_reaches_it(stack):
    api, upstream, painel = stack
    api.version = "1.0.1"
    status, _, body = _call(f"{painel}/api/books/11/ingest", method="POST",
                            body={}, headers={serve.UPSTREAM_HEADER: upstream})
    assert status == 403
    assert json.loads(body)["painel"] == "refused"
    assert not any(method == "POST" for method, _, _ in api.seen)


def test_event_stream_is_relayed_frame_by_frame(stack):
    _, upstream, painel = stack
    url = f"{painel}/api/jobs/abc/events?__upstream={urllib.parse.quote(upstream)}"
    request = urllib.request.Request(url, headers={"Accept": "text/event-stream"})
    with urllib.request.urlopen(request, timeout=10) as response:
        assert is_event_stream(response.headers.get("Content-Type"))
        text = response.read().decode()
    assert text.count("event: progress") == 3
    assert 'data: {"done": 2}' in text


def test_static_index_is_served(stack):
    _, _, painel = stack
    status, headers, body = _call(f"{painel}/")
    assert status == 200
    assert headers.get("Content-Type", "").startswith("text/html")
    assert b"<html" in body.lower()


def test_static_javascript_has_a_javascript_mime_type(stack):
    _, _, painel = stack
    status, headers, _ = _call(f"{painel}/app.js")
    assert status == 200
    assert headers.get("Content-Type", "").startswith("text/javascript")
