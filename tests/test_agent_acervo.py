"""The acervo client, exercised without a server.

`urlopen` is the only seam that touches the network, so every test here swaps
it for a fake and asserts on the URL the client built and the error it raised.
"""
from __future__ import annotations

import io
import json
import urllib.error

import pytest

from agent.acervo import Acervo, AcervoError, AcervoUnavailable


class FakeOpener:
    """Records the request it was handed and replays a canned response."""

    def __init__(self, payload=None, status=200, detail=""):
        self.payload = payload if payload is not None else {}
        self.status = status
        self.detail = detail
        self.requests = []

    def __call__(self, request, timeout=None):
        self.requests.append(request)
        if self.status >= 400:
            body = json.dumps({"detail": self.detail}).encode()
            raise urllib.error.HTTPError(
                request.full_url, self.status, self.detail, {}, io.BytesIO(body))

        class Response(io.BytesIO):
            def __enter__(self_inner):
                return self_inner

            def __exit__(self_inner, *args):
                return False

        return Response(json.dumps(self.payload).encode())


def client(opener) -> Acervo:
    acervo = Acervo(base="http://127.0.0.1:8001")
    acervo._open = opener
    return acervo


def test_search_builds_a_query_string_and_returns_the_payload():
    opener = FakeOpener({"question": "amor fati", "passages": []})
    result = client(opener).search("amor fati", top=3, excerpt=80)

    url = opener.requests[0].full_url
    assert url.startswith("http://127.0.0.1:8001/search?")
    assert "q=amor%20fati" in url
    assert "top=3" in url and "excerpt=80" in url
    assert result["question"] == "amor fati"


def test_none_valued_parameters_are_dropped():
    opener = FakeOpener({"passages": []})
    client(opener).search("seneca", book=None, rerank=None)

    assert "book=" not in opener.requests[0].full_url
    assert "rerank=" not in opener.requests[0].full_url


def test_repeated_parameters_are_sent_once_per_value():
    opener = FakeOpener({"passages": []})
    client(opener).search("virtue", book=[11, 1656])

    url = opener.requests[0].full_url
    assert "book=11" in url and "book=1656" in url


def test_ingest_posts_a_json_body():
    opener = FakeOpener({"job_id": "j1", "state": "queued"})
    result = client(opener).ingest(2680, reingest=True)

    request = opener.requests[0]
    assert request.get_method() == "POST"
    assert request.full_url.endswith("/books/2680/ingest")
    assert json.loads(request.data.decode()) == {"reingest": True}
    assert result["job_id"] == "j1"


def test_delete_uses_the_delete_verb():
    opener = FakeOpener({"book_id": 2680, "removed": True})
    client(opener).delete_book(2680)

    assert opener.requests[0].get_method() == "DELETE"


def test_503_raises_the_unavailable_subclass():
    opener = FakeOpener(status=503, detail="every strategy warned")

    with pytest.raises(AcervoUnavailable) as caught:
        client(opener).search("anything")

    assert caught.value.status == 503
    assert "every strategy warned" in caught.value.detail


def test_other_errors_raise_the_base_error_and_carry_the_detail():
    opener = FakeOpener(status=404, detail="book 99 not ingested")

    with pytest.raises(AcervoError) as caught:
        client(opener).delete_book(99)

    assert not isinstance(caught.value, AcervoUnavailable)
    assert caught.value.status == 404
    assert "book 99 not ingested" in caught.value.detail


def test_a_refused_connection_also_raises_the_unavailable_subclass():
    """The most common way the acervo is down is not running at all — a 503
    is only one of the two shapes a broken store takes."""
    def opener(request, timeout=None):
        raise urllib.error.URLError("connection refused")

    with pytest.raises(AcervoUnavailable) as caught:
        client(opener).search("anything")

    assert caught.value.status == 0
    assert "connection refused" in caught.value.detail
