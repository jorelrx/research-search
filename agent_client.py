"""Minimal API client for the acervo agent role. Read-only + ingest.
Used by the agent-user to search, discover, ingest, and compose texts.
"""
import json
import sys
import urllib.parse
import urllib.request

BASE = "http://localhost:8000"


def _get(path, params=None, timeout=30):
    url = BASE + path
    if params:
        parts = []
        for k, v in params.items():
            if v is None:
                continue
            if isinstance(v, list):
                for item in v:
                    parts.append(f"{k}={urllib.parse.quote(str(item))}")
            else:
                parts.append(f"{k}={urllib.parse.quote(str(v))}")
        url += "?" + "&".join(parts)
    req = urllib.request.Request(url, headers={"Accept": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8"))


def _post(path, params=None, body=None, timeout=30):
    url = BASE + path
    if params:
        q = "&".join(f"{k}={urllib.parse.quote(str(v))}" for k, v in params.items() if v is not None)
        url += "?" + q
    data = json.dumps(body or {}).encode("utf-8")
    req = urllib.request.Request(url, data=data, headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8"))


def search(q, **kw):
    params = {"q": q}
    params.update(kw)
    return _get("/search", params)


def search_books(q, **kw):
    params = {"q": q}
    params.update(kw)
    return _get("/books/search", params)


def search_divisions(q, **kw):
    params = {"q": q}
    params.update(kw)
    return _get("/divisions/search", params)


def discover(q, **kw):
    params = {"q": q}
    params.update(kw)
    return _get("/discover", params)


def list_books():
    return _get("/books")


def get_book(bid):
    return _get(f"/books/{bid}")


def get_fragment(bid, path, radius=1):
    return _get(f"/books/{bid}/fragments/{path}", {"radius": radius})


def ingest(bid, reingest=False):
    return _post(f"/books/{bid}/ingest", body={"reingest": reingest})


def get_job(jid):
    return _get(f"/jobs/{jid}")


if __name__ == "__main__":
    cmd = sys.argv[1]
    if cmd == "search":
        print(json.dumps(search(sys.argv[2], excerpt=80, top=3, explain=True), ensure_ascii=False, indent=1))
    elif cmd == "discover":
        print(json.dumps(discover(sys.argv[2], limit=10), ensure_ascii=False, indent=1))
    elif cmd == "books":
        b = list_books()
        for x in b["books"]:
            print(x["id"], x["title"], x["languages"], x["stage"])
    elif cmd == "book":
        print(json.dumps(get_book(int(sys.argv[2])), ensure_ascii=False, indent=1))
    elif cmd == "frag":
        print(json.dumps(get_fragment(int(sys.argv[2]), sys.argv[3], radius=int(sys.argv[4]) if len(sys.argv) > 4 else 1), ensure_ascii=False, indent=1))
