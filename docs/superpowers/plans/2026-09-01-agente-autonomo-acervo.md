# Agente autônomo do acervo — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A local LLM drives the acervo HTTP API on its own — writing its own curriculum of questions, discovering books, ingesting them, re-searching to verify the gap closed, and removing what came in bad — running until the user stops it.

**Architecture:** `tools/agent/` is an HTTP-only consumer of `acervo-api`; it never imports `src/`. The model sees fourteen tools, and every invariant is enforced in Python inside `toolbox.py` rather than asked for in the prompt, so a hallucinated book id becomes a tool error the model reads instead of a write to the acervo. Work is split into *episodes*: each is a fresh conversation seeded by a fixed-size digest built from durable SQLite state, so the loop runs for days on a 9B model without the context growing.

**Tech Stack:** Python 3.11, `openai` SDK pointed at LM Studio (`http://localhost:1234/v1`, model `qwen3.8-9b-distill`), stdlib `urllib` for the acervo client, stdlib `sqlite3` for state, `pytest`.

**Spec:** `docs/superpowers/specs/2026-09-01-agente-autonomo-acervo-design.md`

## Global Constraints

- **`tools/agent/` never imports from `src/`.** It speaks HTTP only. This is what makes the test honest.
- **Invariants live in Python, never in the prompt.** Every guard in `toolbox.py` must be enforced by code and covered by a test that a prompt change cannot affect.
- `openai` is added to `requirements.txt`. It must **not** appear anywhere under `src/` — `tests/test_dependency_rule.py` and `tests/test_stores.py` guard that line.
- **Never run `acervo infra reset`, `docker compose down -v`, or delete `C:\dev\research\dados\` in the main checkout.** The 20 ingested books there are the gold set's corpus.
- Identifiers, docstrings and comments in **English**. Prose docs in **Portuguese**. (`CLAUDE.md` § Conventions.)
- Worktree API is `http://127.0.0.1:8001`; worktree Postgres is `5433`; worktree Qdrant is `6334`. The main checkout keeps 8000/5432/6333.
- Tests run from the worktree root with the main checkout's interpreter and the worktree's `src` first on the path:
  `PYTHONPATH="C:/dev/research/.claude/worktrees/teste-geral/src" C:/dev/research/.venv/Scripts/python.exe -m pytest`
  Without that `PYTHONPATH`, the editable install's `.pth` resolves `src` to the **main checkout**.
- `pyproject.toml` already sets `pythonpath = ["src", "tools"]` for pytest, so tests import the agent as `agent.<module>`, while the CLI runs as `python -m tools.agent` from the repo root. Both work because every intra-package import inside `tools/agent/` is **relative** (`from .state import State`). Do not use absolute `tools.agent.…` or `agent.…` imports inside the package.
- No test may call LM Studio or the network.
- **Known non-regression:** with the worktree pointed at its own empty acervo, `tests/test_api_live.py` and `tests/test_dense_integrity_live.py` fail (7 tests, measured at Task 2). They need an ingested corpus; this acervo starts empty on purpose. Every other test must pass.

---

### Task 1: Two acervos side by side

The worktree gets its own Postgres, Qdrant and API on different ports and container names, with an empty data directory. The main checkout's acervo keeps running, untouched.

**Files:**
- Modify: `docker-compose.yml` (worktree copy only)
- Create: `.env` (worktree only — already gitignored; verify)
- Create: `docs/medicoes/2026-09-01-infra-teste-geral.txt`

**Interfaces:**
- Consumes: nothing.
- Produces: a reachable `http://127.0.0.1:8001` serving an empty acervo. Every later task's integration step assumes this base URL.

- [ ] **Step 1: Confirm `.env` is ignored before writing secrets-shaped config**

Run: `git check-ignore -v .env`
Expected: a line naming `.gitignore` and the `.env` rule. If it prints nothing, add `.env` to `.gitignore` and commit that first — `.env` must never be committed.

- [ ] **Step 2: Rewrite the worktree's `docker-compose.yml`**

Replace the whole file with this. Only container names and host ports change; images stay pinned to the versions `CLAUDE.md` requires.

```yaml
services:
  postgres:
    image: postgres:18.6
    container_name: acervo-teste-postgres
    environment:
      POSTGRES_USER: acervo
      POSTGRES_PASSWORD: acervo
      POSTGRES_DB: acervo
      PGDATA: /var/lib/postgresql/data
    ports: ["5433:5432"]
    volumes: ["./dados/postgres:/var/lib/postgresql/data"]
    healthcheck:
      test: ["CMD-SHELL", "pg_isready -U acervo -d acervo"]
      interval: 5s
      timeout: 5s
      retries: 20

  qdrant:
    image: qdrant/qdrant:v1.19.0
    container_name: acervo-teste-qdrant
    ports: ["6334:6333"]
    volumes: ["./dados/qdrant:/qdrant/storage"]
    healthcheck:
      test: ["CMD-SHELL", "bash -c ':> /dev/tcp/127.0.0.1/6333'"]
      interval: 5s
      timeout: 5s
      retries: 20
```

The container-side ports stay 5432/6333 — only the published host ports move. `POSTGRES_DSN` and `QDRANT_URL` below use the host ports.

- [ ] **Step 3: Write the worktree `.env`**

```
POSTGRES_DSN=postgresql://acervo:acervo@localhost:5433/acervo
QDRANT_URL=http://localhost:6334
MODELS_DIR=C:/dev/research/dados/modelos
API_PORT=8001
```

`MODELS_DIR` points at the main checkout's cache deliberately: BGE-M3 is ~2GB and `huggingface_hub` cannot symlink on this Windows box, so a worktree-local cache downloads a second copy. `API_PORT` is read by `settings()` (`src/infrastructure/config/settings.py:162`), so the console script and the `uvicorn` invocation below agree on the port.

- [ ] **Step 4: Start the worktree's databases**

Run from the worktree root:
```bash
docker compose up -d
docker ps --format "{{.Names}}\t{{.Ports}}"
```
Expected: four containers running — `acervo-postgres`, `acervo-qdrant` (the main checkout's, still up) plus `acervo-teste-postgres` on `0.0.0.0:5433->5432/tcp` and `acervo-teste-qdrant` on `0.0.0.0:6334->6333/tcp`.

If a port is already taken, stop — do **not** stop the main checkout's containers to free it. Pick another free port and update `.env` to match.

- [ ] **Step 5: Provision the empty schema**

```bash
PYTHONPATH="C:/dev/research/.claude/worktrees/teste-geral/src" \
  C:/dev/research/.venv/Scripts/python.exe -m presentation.cli.main infra status
```
Expected: both services reachable, and the acervo empty. If the console script `acervo` resolves to the main checkout's install, use the `-m` form above — it is the form that respects `PYTHONPATH`.

- [ ] **Step 6: Serve the API on 8001 and verify it is the empty acervo**

```bash
PYTHONPATH="C:/dev/research/.claude/worktrees/teste-geral/src" \
  C:/dev/research/.venv/Scripts/python.exe -m uvicorn presentation.api.main:app --port 8001 &
curl -s http://127.0.0.1:8001/health
curl -s http://127.0.0.1:8001/books
curl -s http://127.0.0.1:8000/books | head -c 200
```
Expected: `/health` reports both stores up; `http://127.0.0.1:8001/books` returns `{"total":0,"books":[]}`; `http://127.0.0.1:8000/books` still lists the main checkout's 20 books. **Both facts matter** — the second is the proof the main acervo survived.

- [ ] **Step 7: Record the measurement**

Write `docs/medicoes/2026-09-01-infra-teste-geral.txt` with the exact output of the three curls from Step 6, and one line naming the date and the worktree path.

- [ ] **Step 8: Commit**

```bash
git add docker-compose.yml docs/medicoes/2026-09-01-infra-teste-geral.txt
git commit -m "test: run the test acervo on its own ports beside the main one"
```

`.env` is not committed.

---

### Task 2: `acervo.py` — the HTTP client

**Files:**
- Create: `tools/agent/__init__.py`
- Create: `tools/agent/acervo.py`
- Test: `tests/test_agent_acervo.py`

**Interfaces:**
- Consumes: nothing.
- Produces:
  - `class AcervoError(Exception)` with attributes `status: int`, `detail: str`
  - `class AcervoUnavailable(AcervoError)` — raised only on HTTP 503
  - `class Acervo` with `__init__(self, base: str = "http://127.0.0.1:8001", timeout: int = 60)` and methods:
    `search(q, **kw) -> dict`, `search_books(q, **kw) -> dict`, `search_divisions(q, **kw) -> dict`,
    `discover(q, limit=10) -> dict`, `list_books() -> dict`, `get_book(book_id) -> dict`,
    `get_fragment(book_id, path, radius=1) -> dict`, `parse_book(book_id, tree=False) -> dict`,
    `ingest(book_id, reingest=False) -> dict`, `reindex(book_id) -> dict`,
    `delete_book(book_id) -> dict`, `job_status(job_id) -> dict`

- [ ] **Step 1: Write the failing test**

Create `tests/test_agent_acervo.py`:

```python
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
```

- [ ] **Step 2: Run it to make sure it fails**

Run: `PYTHONPATH="C:/dev/research/.claude/worktrees/teste-geral/src" C:/dev/research/.venv/Scripts/python.exe -m pytest tests/test_agent_acervo.py -q`
Expected: FAIL — `ModuleNotFoundError: No module named 'agent'`.

- [ ] **Step 3: Create the package marker**

Create `tools/agent/__init__.py`:

```python
"""An LLM consumer of the acervo HTTP API.

Nothing here imports from `src/` — the agent speaks HTTP and nothing else,
which is the whole point: if it needed an import from `application/`, it
would not be using the API.
"""
```

- [ ] **Step 4: Write the client**

Create `tools/agent/acervo.py`:

```python
"""HTTP client for `acervo-api`.

Grown from `agent_client.py` (commit d0888a2), kept on stdlib so the agent's
only third-party dependency is the LLM SDK. `base` is a parameter rather than
a module constant because the test acervo answers on 8001 while the main one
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
    """A 503 from `GET /search`: every strategy warned and nothing came back.

    Distinct from an empty 200 on purpose. An empty 200 says something about
    the acervo's *coverage*; a 503 says something about its *health*, and only
    one of the two should make the agent stop asking.
    """


class Acervo:
    def __init__(self, base: str = "http://127.0.0.1:8001",
                 timeout: int = 60) -> None:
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
            raise AcervoError(0, f"cannot reach {self.base}: {error.reason}") from error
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
```

- [ ] **Step 5: Run the tests to verify they pass**

Run: `PYTHONPATH="C:/dev/research/.claude/worktrees/teste-geral/src" C:/dev/research/.venv/Scripts/python.exe -m pytest tests/test_agent_acervo.py -q`
Expected: 7 passed.

- [ ] **Step 6: Smoke it against the live test API**

```bash
PYTHONPATH="C:/dev/research/.claude/worktrees/teste-geral/src;C:/dev/research/.claude/worktrees/teste-geral/tools" \
  C:/dev/research/.venv/Scripts/python.exe -c "from agent.acervo import Acervo; print(Acervo().list_books())"
```
Expected: `{'total': 0, 'books': []}`.

- [ ] **Step 7: Commit**

```bash
git add tools/agent/__init__.py tools/agent/acervo.py tests/test_agent_acervo.py
git commit -m "feat: an HTTP-only client the agent uses to reach the acervo"
```

---

### Task 3: `state.py` — durable state

**Files:**
- Create: `tools/agent/state.py`
- Test: `tests/test_agent_state.py`

**Interfaces:**
- Consumes: nothing.
- Produces:
  - `@dataclass(frozen=True) class Question` with fields `id: int`, `text: str`, `language: str`, `kind: str`, `last_verdict: str`
  - `class State` with `__init__(self, path: Path)` and methods:
    `add_question(text, language, kind) -> int`,
    `record_probe(question_id, top1_book, top1_path, verdict, note) -> None`,
    `open_questions(limit=10) -> list[Question]`,
    `counts() -> dict[str, int]`,
    `language_coverage() -> dict[str, int]`,
    `allow(book_id, query) -> None`, `is_allowed(book_id) -> bool`,
    `note_book(book_id, title, discovered_by, parsed_coverage=None) -> None`,
    `mark_ingested(book_id) -> None`, `mark_removed(book_id) -> None`,
    `agent_ingested(book_id) -> bool`, `find_question(text) -> int | None`,
    `log_decision(episode_id, tool, args, result_summary) -> None`,
    `recent_decisions(limit=10) -> list[str]`,
    `decision_counts() -> dict[str, int]`,
    `start_episode() -> int`, `close_episode(episode_id, cycles, closing_note) -> None`,
    `last_closing_note() -> str`,
    `set_pending_job(episode_id, job_id) -> None`, `pending_job() -> str`,
    `books(...) -> list[dict]` returning every row of `book`

- [ ] **Step 1: Write the failing test**

Create `tests/test_agent_state.py`:

```python
"""Durable state for the agent. Every assertion here is a round trip through
a real SQLite file — the store is small enough that faking it would only test
the fake.
"""
from __future__ import annotations

import pytest

from agent.state import State


@pytest.fixture()
def state(tmp_path):
    return State(tmp_path / "state.db")


def test_a_question_comes_back_open_until_a_probe_answers_it(state):
    question_id = state.add_question("What is amor fati?", "en", "concept")

    assert [q.id for q in state.open_questions()] == [question_id]

    state.record_probe(question_id, top1_book=None, top1_path=None,
                       verdict="empty", note="nothing ingested yet")
    assert [q.id for q in state.open_questions()] == [question_id]

    state.record_probe(question_id, top1_book=1656, top1_path="ch3/p2",
                       verdict="answered", note="Epictetus, Discourses")
    assert state.open_questions() == []


def test_open_questions_report_their_latest_verdict_and_are_oldest_first(state):
    first = state.add_question("Q1", "en", "concept")
    second = state.add_question("Q2", "pt", "concept")
    state.record_probe(first, None, None, "weak", "wrong book")

    opened = state.open_questions(limit=10)
    assert [q.id for q in opened] == [first, second]
    assert opened[0].last_verdict == "weak"
    assert opened[1].last_verdict == ""


def test_open_questions_respects_the_limit(state):
    for index in range(5):
        state.add_question(f"Q{index}", "en", "concept")

    assert len(state.open_questions(limit=2)) == 2


def test_counts_and_language_coverage_summarise_the_curriculum(state):
    english = state.add_question("Q1", "en", "concept")
    state.add_question("Q2", "en", "concept")
    state.add_question("Q3", "pt", "concept")
    state.record_probe(english, 11, "ch1/p1", "answered", "")

    assert state.counts() == {"questions": 3, "answered": 1, "open": 2,
                              "books_ingested": 0, "books_removed": 0}
    assert state.language_coverage() == {"en": 2, "pt": 1}


def test_the_allowlist_only_admits_what_discover_returned(state):
    assert state.is_allowed(2680) is False

    state.allow(2680, query="stoicism")
    assert state.is_allowed(2680) is True


def test_a_book_is_agent_ingested_only_between_ingest_and_removal(state):
    state.note_book(2680, "Meditations", discovered_by="stoicism",
                    parsed_coverage=0.97)
    assert state.agent_ingested(2680) is False

    state.mark_ingested(2680)
    assert state.agent_ingested(2680) is True

    state.mark_removed(2680)
    assert state.agent_ingested(2680) is False
    assert state.counts()["books_removed"] == 1


def test_marking_a_book_ingested_does_not_erase_what_discover_learned(state):
    """`note_book` is called again with blanks by `mark_ingested`; the title
    and the query that found the book must survive that."""
    state.note_book(2680, "Meditations", discovered_by="stoicism",
                    parsed_coverage=0.97)

    state.mark_ingested(2680)

    stored = state.books()[0]
    assert stored["title"] == "Meditations"
    assert stored["discovered_by"] == "stoicism"
    assert stored["parsed_coverage"] == 0.97


def test_a_later_note_book_still_fills_in_what_was_blank(state):
    state.note_book(2680, "", "stoicism")

    state.note_book(2680, "Meditations", "", parsed_coverage=0.97)

    stored = state.books()[0]
    assert stored["title"] == "Meditations"
    assert stored["discovered_by"] == "stoicism"


def test_find_question_returns_the_row_id_or_none(state):
    assert state.find_question("What is amor fati?") is None

    question_id = state.add_question("What is amor fati?", "en", "concept")
    assert state.find_question("What is amor fati?") == question_id


def test_decisions_are_logged_newest_first_and_counted_by_tool(state):
    episode = state.start_episode()
    state.log_decision(episode, "search", {"q": "fate"}, "0 passages")
    state.log_decision(episode, "discover", {"q": "stoicism"}, "10 candidates")
    state.log_decision(episode, "search", {"q": "virtue"}, "3 passages")

    recent = state.recent_decisions(limit=2)
    assert len(recent) == 2
    assert "virtue" in recent[0]
    assert state.decision_counts() == {"search": 2, "discover": 1}


def test_the_closing_note_of_the_last_finished_episode_is_what_seeds_the_next(state):
    assert state.last_closing_note() == ""

    first = state.start_episode()
    state.close_episode(first, cycles=4, closing_note="ingested 2680, verify next")
    second = state.start_episode()
    assert state.last_closing_note() == "ingested 2680, verify next"

    state.close_episode(second, cycles=1, closing_note="verified 2680")
    assert state.last_closing_note() == "verified 2680"


def test_a_pending_job_survives_a_restart(state, tmp_path):
    episode = state.start_episode()
    state.set_pending_job(episode, "job-abc")

    assert State(tmp_path / "state.db").pending_job() == "job-abc"


def test_reopening_the_same_file_keeps_everything(state, tmp_path):
    state.add_question("Q1", "en", "concept")

    assert State(tmp_path / "state.db").counts()["questions"] == 1
```

- [ ] **Step 2: Run it to make sure it fails**

Run: `PYTHONPATH="C:/dev/research/.claude/worktrees/teste-geral/src" C:/dev/research/.venv/Scripts/python.exe -m pytest tests/test_agent_state.py -q`
Expected: FAIL — `ModuleNotFoundError: No module named 'agent.state'`.

- [ ] **Step 3: Write the store**

Create `tools/agent/state.py`:

```python
"""What the agent remembers between episodes.

Six tables, SQLite, written only through the agent's own tools. `decision` is
the one that exists for the reader rather than the agent: without a row per
tool call, a loop that ran for two days leaves nothing legible behind.
"""
from __future__ import annotations

import json
import sqlite3
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS question (
    id         INTEGER PRIMARY KEY,
    text       TEXT NOT NULL,
    language   TEXT NOT NULL,
    kind       TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS probe (
    id          INTEGER PRIMARY KEY,
    question_id INTEGER NOT NULL REFERENCES question(id),
    at          TEXT NOT NULL,
    top1_book   INTEGER,
    top1_path   TEXT,
    verdict     TEXT NOT NULL,
    note        TEXT NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS book (
    id              INTEGER PRIMARY KEY,
    title           TEXT NOT NULL DEFAULT '',
    discovered_by   TEXT NOT NULL DEFAULT '',
    parsed_coverage REAL,
    ingested_at     TEXT,
    verdict         TEXT NOT NULL DEFAULT '',
    removed_at      TEXT
);
CREATE TABLE IF NOT EXISTS allowlist (
    book_id       INTEGER PRIMARY KEY,
    query         TEXT NOT NULL,
    discovered_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS decision (
    id             INTEGER PRIMARY KEY,
    episode_id     INTEGER NOT NULL,
    at             TEXT NOT NULL,
    tool           TEXT NOT NULL,
    args_json      TEXT NOT NULL,
    result_summary TEXT NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS episode (
    id             INTEGER PRIMARY KEY,
    started_at     TEXT NOT NULL,
    ended_at       TEXT,
    cycles         INTEGER NOT NULL DEFAULT 0,
    closing_note   TEXT NOT NULL DEFAULT '',
    pending_job    TEXT NOT NULL DEFAULT ''
);
"""


@dataclass(frozen=True)
class Question:
    id: int
    text: str
    language: str
    kind: str
    last_verdict: str


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class State:
    def __init__(self, path: Path) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(self.path, check_same_thread=False)
        self.db.row_factory = sqlite3.Row
        self.db.executescript(SCHEMA)
        self.db.commit()

    def _write(self, sql: str, params: tuple = ()) -> sqlite3.Cursor:
        cursor = self.db.execute(sql, params)
        self.db.commit()
        return cursor

    # -- curriculum --------------------------------------------------------

    def add_question(self, text: str, language: str, kind: str) -> int:
        cursor = self._write(
            "INSERT INTO question (text, language, kind, created_at) "
            "VALUES (?, ?, ?, ?)", (text, language, kind, _now()))
        return int(cursor.lastrowid)

    def record_probe(self, question_id: int, top1_book: int | None,
                     top1_path: str | None, verdict: str, note: str) -> None:
        self._write(
            "INSERT INTO probe (question_id, at, top1_book, top1_path, verdict, note) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (question_id, _now(), top1_book, top1_path, verdict, note))

    def find_question(self, text: str) -> int | None:
        """The id of a question already asked verbatim, open or answered.

        Exists so `toolbox` never reaches into `self.db` for its own SQL:
        recording a second verdict on the same question must update that
        question, not add a duplicate to the curriculum.
        """
        row = self.db.execute(
            "SELECT id FROM question WHERE text = ? ORDER BY id LIMIT 1",
            (text,)).fetchone()
        return int(row["id"]) if row else None

    def open_questions(self, limit: int = 10) -> list[Question]:
        """Oldest first, and only those never probed to `answered`.

        The verdict shown is the latest one, so a question probed `empty` and
        then `weak` reads as `weak` — the agent should see where it got to,
        not where it started.
        """
        rows = self.db.execute(
            "SELECT q.id, q.text, q.language, q.kind, "
            "       COALESCE((SELECT p.verdict FROM probe p "
            "                 WHERE p.question_id = q.id "
            "                 ORDER BY p.id DESC LIMIT 1), '') AS last_verdict "
            "FROM question q "
            "WHERE NOT EXISTS (SELECT 1 FROM probe p "
            "                  WHERE p.question_id = q.id AND p.verdict = 'answered') "
            "ORDER BY q.id ASC LIMIT ?", (limit,)).fetchall()
        return [Question(row["id"], row["text"], row["language"], row["kind"],
                         row["last_verdict"]) for row in rows]

    def counts(self) -> dict[str, int]:
        one = lambda sql: int(self.db.execute(sql).fetchone()[0])  # noqa: E731
        questions = one("SELECT COUNT(*) FROM question")
        answered = one("SELECT COUNT(DISTINCT question_id) FROM probe "
                       "WHERE verdict = 'answered'")
        return {
            "questions": questions,
            "answered": answered,
            "open": questions - answered,
            "books_ingested": one("SELECT COUNT(*) FROM book "
                                  "WHERE ingested_at IS NOT NULL "
                                  "AND removed_at IS NULL"),
            "books_removed": one("SELECT COUNT(*) FROM book "
                                 "WHERE removed_at IS NOT NULL"),
        }

    def language_coverage(self) -> dict[str, int]:
        rows = self.db.execute(
            "SELECT language, COUNT(*) AS n FROM question "
            "GROUP BY language ORDER BY n DESC, language ASC").fetchall()
        return {row["language"]: int(row["n"]) for row in rows}

    # -- books -------------------------------------------------------------

    def allow(self, book_id: int, query: str) -> None:
        self._write(
            "INSERT OR REPLACE INTO allowlist (book_id, query, discovered_at) "
            "VALUES (?, ?, ?)", (book_id, query, _now()))

    def is_allowed(self, book_id: int) -> bool:
        return self.db.execute(
            "SELECT 1 FROM allowlist WHERE book_id = ?",
            (book_id,)).fetchone() is not None

    def note_book(self, book_id: int, title: str, discovered_by: str,
                  parsed_coverage: float | None = None) -> None:
        """Upsert that only ever fills blanks in.

        Callers reach this from three directions — `discover` knows the title
        and the query, `parse_book` knows the coverage, `mark_ingested` knows
        neither — so an empty argument means "I don't know", never "erase it".
        """
        self._write(
            "INSERT INTO book (id, title, discovered_by, parsed_coverage) "
            "VALUES (?, ?, ?, ?) "
            "ON CONFLICT(id) DO UPDATE SET "
            "  title = CASE WHEN excluded.title <> '' "
            "               THEN excluded.title ELSE book.title END, "
            "  discovered_by = CASE WHEN excluded.discovered_by <> '' "
            "                       THEN excluded.discovered_by "
            "                       ELSE book.discovered_by END, "
            "  parsed_coverage = COALESCE(excluded.parsed_coverage, "
            "                             book.parsed_coverage)",
            (book_id, title, discovered_by, parsed_coverage))

    def mark_ingested(self, book_id: int) -> None:
        self.note_book(book_id, "", "")
        self._write("UPDATE book SET ingested_at = ?, removed_at = NULL "
                    "WHERE id = ?", (_now(), book_id))

    def mark_removed(self, book_id: int) -> None:
        self._write("UPDATE book SET removed_at = ? WHERE id = ?",
                    (_now(), book_id))

    def agent_ingested(self, book_id: int) -> bool:
        return self.db.execute(
            "SELECT 1 FROM book WHERE id = ? AND ingested_at IS NOT NULL "
            "AND removed_at IS NULL", (book_id,)).fetchone() is not None

    def books(self) -> list[dict]:
        return [dict(row) for row in self.db.execute(
            "SELECT * FROM book ORDER BY id").fetchall()]

    # -- audit -------------------------------------------------------------

    def log_decision(self, episode_id: int, tool: str, args: dict,
                     result_summary: str) -> None:
        self._write(
            "INSERT INTO decision (episode_id, at, tool, args_json, result_summary) "
            "VALUES (?, ?, ?, ?, ?)",
            (episode_id, _now(), tool, json.dumps(args, ensure_ascii=False),
             result_summary))

    def recent_decisions(self, limit: int = 10) -> list[str]:
        rows = self.db.execute(
            "SELECT tool, args_json, result_summary FROM decision "
            "ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
        return [f"{row['tool']}({row['args_json']}) -> {row['result_summary']}"
                for row in rows]

    def decision_counts(self) -> dict[str, int]:
        rows = self.db.execute(
            "SELECT tool, COUNT(*) AS n FROM decision "
            "GROUP BY tool ORDER BY n DESC, tool ASC").fetchall()
        return {row["tool"]: int(row["n"]) for row in rows}

    # -- episodes ----------------------------------------------------------

    def start_episode(self) -> int:
        cursor = self._write(
            "INSERT INTO episode (started_at) VALUES (?)", (_now(),))
        return int(cursor.lastrowid)

    def close_episode(self, episode_id: int, cycles: int,
                      closing_note: str) -> None:
        self._write("UPDATE episode SET ended_at = ?, cycles = ?, "
                    "closing_note = ? WHERE id = ?",
                    (_now(), cycles, closing_note, episode_id))

    def last_closing_note(self) -> str:
        row = self.db.execute(
            "SELECT closing_note FROM episode WHERE ended_at IS NOT NULL "
            "ORDER BY id DESC LIMIT 1").fetchone()
        return row["closing_note"] if row else ""

    def set_pending_job(self, episode_id: int, job_id: str) -> None:
        self._write("UPDATE episode SET pending_job = ? WHERE id = ?",
                    (job_id, episode_id))

    def pending_job(self) -> str:
        row = self.db.execute(
            "SELECT pending_job FROM episode WHERE pending_job <> '' "
            "ORDER BY id DESC LIMIT 1").fetchone()
        return row["pending_job"] if row else ""
```

- [ ] **Step 4: Run the tests to verify they pass**

Run: `PYTHONPATH="C:/dev/research/.claude/worktrees/teste-geral/src" C:/dev/research/.venv/Scripts/python.exe -m pytest tests/test_agent_state.py -q`
Expected: 13 passed.

- [ ] **Step 5: Commit**

```bash
git add tools/agent/state.py tests/test_agent_state.py
git commit -m "feat: durable state so the agent remembers across episodes"
```

---

### Task 4: `toolbox.py` — the tool surface and its invariants

This is the task the whole design rests on. Every guard here must be code, and every guard must have a test that a prompt change cannot affect.

**Files:**
- Create: `tools/agent/toolbox.py`
- Test: `tests/test_agent_toolbox.py`

**Interfaces:**
- Consumes: `agent.acervo.Acervo`, `agent.acervo.AcervoError`, `agent.acervo.AcervoUnavailable`, `agent.state.State`.
- Produces:
  - `TOOLS: list[dict]` — OpenAI-shaped tool schemas, 14 entries
  - `class Toolbox` with `__init__(self, acervo, state, episode_id: int)`, attributes `finished: bool`, `closing_note: str`, `unavailable_streak: int`, and method `call(self, name: str, args: dict) -> dict`
  - `call` never raises for an expected failure: it returns `{"error": "..."}` so the model reads it and corrects.

- [ ] **Step 1: Write the failing test**

Create `tests/test_agent_toolbox.py`:

```python
"""The invariants. These are the tests that make the difference between a 9B
model drifting and a 9B model damaging the acervo, so each one names the
damage it prevents.
"""
from __future__ import annotations

import pytest

from agent.acervo import AcervoError, AcervoUnavailable
from agent.state import State
from agent.toolbox import TOOLS, Toolbox


class FakeAcervo:
    """Records writes and replays canned reads."""

    def __init__(self, **canned):
        self.canned = canned
        self.calls = []

    def __getattr__(self, name):
        def method(*args, **kwargs):
            self.calls.append((name, args, kwargs))
            value = self.canned.get(name, {})
            if isinstance(value, Exception):
                raise value
            return value
        return method


@pytest.fixture()
def state(tmp_path):
    return State(tmp_path / "state.db")


def box(acervo, state) -> Toolbox:
    return Toolbox(acervo=acervo, state=state, episode_id=state.start_episode())


# -- the allowlist -------------------------------------------------------


def test_ingest_of_a_book_discover_never_returned_is_refused(state):
    """Prevents: a hallucinated Gutenberg id reaching POST /books/{id}/ingest."""
    acervo = FakeAcervo()
    result = box(acervo, state).call("ingest", {"book_id": 999999})

    assert "error" in result
    assert "discover" in result["error"]
    assert acervo.calls == []


def test_discover_puts_its_candidates_on_the_allowlist(state):
    acervo = FakeAcervo(discover={"query": "stoicism", "candidates": [
        {"id": 2680, "title": "Meditations", "authors": ["Aurelius"],
         "languages": ["en"], "subjects": [], "ingested": False}]})
    toolbox = box(acervo, state)

    toolbox.call("discover", {"q": "stoicism", "limit": 10})
    assert state.is_allowed(2680) is True

    toolbox.acervo = FakeAcervo(ingest={"job_id": "j1", "state": "queued"})
    assert toolbox.call("ingest", {"book_id": 2680}) == {
        "job_id": "j1", "state": "queued"}


def test_parse_book_is_gated_by_the_same_allowlist(state):
    """Prevents: burning seconds of HTML fetch on an id the model invented."""
    acervo = FakeAcervo()
    result = box(acervo, state).call("parse_book", {"book_id": 424242})

    assert "error" in result
    assert acervo.calls == []


# -- removal -------------------------------------------------------------


def test_delete_of_a_book_the_agent_did_not_ingest_is_refused(state):
    """Prevents: the agent removing a book a human ingested."""
    acervo = FakeAcervo(get_book={"id": 11, "dense": "ok", "coverage": 0.99})
    result = box(acervo, state).call("delete_book", {"book_id": 11})

    assert "error" in result
    assert "did not ingest" in result["error"]
    assert acervo.calls == []


def test_delete_of_a_healthy_book_the_agent_ingested_is_refused(state):
    """Prevents: the agent churning its own good work."""
    state.allow(2680, "stoicism")
    state.mark_ingested(2680)
    acervo = FakeAcervo(get_book={"id": 2680, "dense": "ok", "coverage": 0.97})

    result = box(acervo, state).call("delete_book", {"book_id": 2680})

    assert "error" in result
    assert "healthy" in result["error"]
    assert all(call[0] != "delete_book" for call in acervo.calls)


def test_delete_is_allowed_when_the_dense_index_is_dead(state):
    state.allow(2680, "stoicism")
    state.mark_ingested(2680)
    acervo = FakeAcervo(get_book={"id": 2680, "dense": "DEAD", "coverage": 0.97},
                        delete_book={"book_id": 2680, "removed": True})

    result = box(acervo, state).call("delete_book", {"book_id": 2680})

    assert result == {"book_id": 2680, "removed": True}
    assert state.agent_ingested(2680) is False


def test_delete_is_allowed_when_coverage_is_below_the_gate(state):
    state.allow(2680, "stoicism")
    state.mark_ingested(2680)
    acervo = FakeAcervo(get_book={"id": 2680, "dense": "ok", "coverage": 0.62},
                        delete_book={"book_id": 2680, "removed": True})

    assert box(acervo, state).call("delete_book", {"book_id": 2680})["removed"]


def test_reindex_is_limited_to_books_the_agent_ingested(state):
    acervo = FakeAcervo()
    result = box(acervo, state).call("reindex", {"book_id": 11})

    assert "error" in result
    assert acervo.calls == []


# -- search and the 503 contract -----------------------------------------


def test_an_empty_result_is_not_reported_as_a_failure(state):
    acervo = FakeAcervo(search={"question": "x", "passages": [], "warnings": []})
    result = box(acervo, state).call("search", {"q": "x"})

    assert "error" not in result
    assert result["passages"] == []


def test_a_503_is_reported_as_an_unhealthy_acervo_not_as_missing_coverage(state):
    """Prevents: the agent concluding the acervo lacks a subject when in fact
    every strategy failed."""
    acervo = FakeAcervo(search=AcervoUnavailable(503, "every strategy warned"))
    toolbox = box(acervo, state)

    result = toolbox.call("search", {"q": "x"})

    assert "error" in result
    assert "unavailable" in result["error"].lower()
    assert "no coverage" not in result["error"].lower()
    assert toolbox.unavailable_streak == 1


def test_the_unavailable_streak_resets_on_a_good_search(state):
    acervo = FakeAcervo(search=AcervoUnavailable(503, "down"))
    toolbox = box(acervo, state)
    toolbox.call("search", {"q": "x"})
    assert toolbox.unavailable_streak == 1

    toolbox.acervo = FakeAcervo(search={"passages": [], "warnings": []})
    toolbox.call("search", {"q": "y"})
    assert toolbox.unavailable_streak == 0


def test_an_api_error_becomes_a_readable_tool_error(state):
    acervo = FakeAcervo(get_book=AcervoError(404, "book 99 not ingested"))
    result = box(acervo, state).call("get_book", {"book_id": 99})

    assert result["error"] == "404: book 99 not ingested"


# -- bookkeeping tools ---------------------------------------------------


def test_record_writes_the_question_and_its_verdict(state):
    toolbox = box(FakeAcervo(), state)

    toolbox.call("record", {"question": "What is amor fati?", "language": "en",
                            "kind": "concept", "verdict": "empty",
                            "note": "nothing yet"})

    assert state.counts()["questions"] == 1
    assert state.open_questions()[0].last_verdict == "empty"


def test_record_reuses_the_question_row_when_the_text_repeats(state):
    toolbox = box(FakeAcervo(), state)
    args = {"question": "What is amor fati?", "language": "en",
            "kind": "concept", "verdict": "empty", "note": ""}
    toolbox.call("record", args)
    toolbox.call("record", {**args, "verdict": "answered", "note": "found it"})

    assert state.counts() == {"questions": 1, "answered": 1, "open": 0,
                              "books_ingested": 0, "books_removed": 0}


def test_end_episode_sets_the_closing_note_and_finishes(state):
    toolbox = box(FakeAcervo(), state)

    toolbox.call("end_episode", {"note": "ingested 2680, verify next"})

    assert toolbox.finished is True
    assert toolbox.closing_note == "ingested 2680, verify next"


# -- schema hygiene ------------------------------------------------------


def test_every_declared_tool_is_callable_and_every_callable_is_declared(state):
    toolbox = box(FakeAcervo(), state)
    declared = {tool["function"]["name"] for tool in TOOLS}

    assert declared == set(toolbox.handlers)
    assert len(declared) == 14


def test_an_unknown_tool_name_is_an_error_not_a_crash(state):
    assert "error" in box(FakeAcervo(), state).call("rm_rf", {})


def test_every_call_is_logged_as_a_decision(state):
    toolbox = box(FakeAcervo(search={"passages": []}), state)
    toolbox.call("search", {"q": "x"})
    toolbox.call("ingest", {"book_id": 1})

    assert state.decision_counts() == {"search": 1, "ingest": 1}
```

- [ ] **Step 2: Run it to make sure it fails**

Run: `PYTHONPATH="C:/dev/research/.claude/worktrees/teste-geral/src" C:/dev/research/.venv/Scripts/python.exe -m pytest tests/test_agent_toolbox.py -q`
Expected: FAIL — `ModuleNotFoundError: No module named 'agent.toolbox'`.

- [ ] **Step 3: Write the toolbox**

Create `tools/agent/toolbox.py`:

```python
"""What the model can do, and what it cannot.

Every guard in this module is enforced here, in Python — never asked for in
the prompt. A 9B model that drifts produces a tool error it reads and
corrects; it does not produce a write to the acervo. That difference is the
whole reason this file exists rather than a longer system prompt.
"""
from __future__ import annotations

import json
from typing import Any, Callable

from .acervo import Acervo, AcervoError, AcervoUnavailable
from .state import State

#: Below this parsed coverage a book is bad enough to remove. Matches the
#: API's own `MIN_COVERAGE` default, so the agent and the ingestion gate agree
#: on what "too little text captured" means.
MIN_COVERAGE = 0.90

_VERDICTS = ("answered", "weak", "empty")


def _schema(name: str, description: str, properties: dict,
            required: list[str]) -> dict:
    return {"type": "function", "function": {
        "name": name, "description": description,
        "parameters": {"type": "object", "properties": properties,
                       "required": required}}}


TOOLS: list[dict] = [
    _schema("search", "Search the acervo's passages. Returns passages with "
                      "book title, citable path and text. An empty list means "
                      "the acervo does not cover the question.",
            {"q": {"type": "string", "description": "The question."},
             "top": {"type": "integer", "description": "How many passages, default 8."},
             "excerpt": {"type": "integer", "description": "Words per passage, default 120."},
             "language": {"type": "string", "description": "Restrict to a language code."},
             "rerank": {"type": "boolean", "description": "Slower, better ordering."}},
            ["q"]),
    _schema("search_books", "Search the catalogue — title, authors and "
                            "subjects, never the book's contents.",
            {"q": {"type": "string"}, "top": {"type": "integer"}}, ["q"]),
    _schema("search_divisions", "Search chapter and section titles.",
            {"q": {"type": "string"}, "book": {"type": "integer"}}, ["q"]),
    _schema("list_books", "Every book in the acervo, with ingestion stage and "
                          "dense-index health.", {}, []),
    _schema("get_book", "One book's detail: coverage, warnings, dense health.",
            {"book_id": {"type": "integer"}}, ["book_id"]),
    _schema("get_fragment", "Read one passage in full, with its neighbours.",
            {"book_id": {"type": "integer"}, "path": {"type": "string"},
             "radius": {"type": "integer"}}, ["book_id", "path"]),
    _schema("discover", "Search Project Gutenberg for books NOT yet in the "
                        "acervo. You must call this before you can parse or "
                        "ingest a book.",
            {"q": {"type": "string"}, "limit": {"type": "integer"}}, ["q"]),
    _schema("parse_book", "Parse a candidate WITHOUT writing anything, to see "
                          "its text coverage before committing to ingest it.",
            {"book_id": {"type": "integer"}}, ["book_id"]),
    _schema("ingest", "Ingest a book. Returns a job_id immediately — the work "
                      "takes minutes. Poll it with job_status.",
            {"book_id": {"type": "integer"},
             "reingest": {"type": "boolean",
                          "description": "Ingest even below the coverage gate."}},
            ["book_id"]),
    _schema("reindex", "Rebuild a book's vectors from the stored text. Returns "
                       "a job_id.", {"book_id": {"type": "integer"}}, ["book_id"]),
    _schema("delete_book", "Remove a book you ingested that came in bad — low "
                           "coverage or a dead dense index.",
            {"book_id": {"type": "integer"}}, ["book_id"]),
    _schema("job_status", "How an ingest or reindex job is going.",
            {"job_id": {"type": "string"}}, ["job_id"]),
    _schema("record", "Record a curriculum question and your verdict on "
                      "whether the acervo answers it. Call this after every "
                      "search you make to judge coverage.",
            {"question": {"type": "string"},
             "language": {"type": "string", "description": "Language you asked in, e.g. en, pt."},
             "kind": {"type": "string", "description": "Your own label for this kind of question."},
             "verdict": {"type": "string", "enum": list(_VERDICTS)},
             "top1_book": {"type": "integer",
                           "description": "Book id of the best passage, if any."},
             "top1_path": {"type": "string",
                           "description": "Path of the best passage, if any."},
             "note": {"type": "string"}},
            ["question", "language", "kind", "verdict"]),
    _schema("end_episode", "Finish this episode. Write what you did and what "
                           "you intend to do next — you will read this note at "
                           "the start of the next episode.",
            {"note": {"type": "string"}}, ["note"]),
]


class Toolbox:
    def __init__(self, acervo: Acervo, state: State, episode_id: int) -> None:
        self.acervo = acervo
        self.state = state
        self.episode_id = episode_id
        self.finished = False
        self.closing_note = ""
        self.unavailable_streak = 0
        self.handlers: dict[str, Callable[[dict], dict]] = {
            "search": self._search,
            "search_books": lambda a: self.acervo.search_books(**a),
            "search_divisions": lambda a: self.acervo.search_divisions(**a),
            "list_books": lambda a: self.acervo.list_books(),
            "get_book": lambda a: self.acervo.get_book(int(a["book_id"])),
            "get_fragment": lambda a: self.acervo.get_fragment(
                int(a["book_id"]), str(a["path"]), int(a.get("radius", 1))),
            "discover": self._discover,
            "parse_book": self._parse_book,
            "ingest": self._ingest,
            "reindex": self._reindex,
            "delete_book": self._delete_book,
            "job_status": lambda a: self.acervo.job_status(str(a["job_id"])),
            "record": self._record,
            "end_episode": self._end_episode,
        }

    def call(self, name: str, args: dict) -> dict:
        handler = self.handlers.get(name)
        if handler is None:
            result = {"error": f"no such tool: {name}. "
                               f"Available: {', '.join(sorted(self.handlers))}"}
        else:
            try:
                result = handler(args)
            except AcervoUnavailable as error:
                self.unavailable_streak += 1
                result = {"error": f"the acervo is unavailable ({error.detail}). "
                                   f"This is a broken store, not a gap in "
                                   f"coverage — do not conclude anything about "
                                   f"the subject."}
            except AcervoError as error:
                result = {"error": f"{error.status}: {error.detail}"}
            except (KeyError, TypeError, ValueError) as error:
                result = {"error": f"bad arguments for {name}: {error}"}
        self.state.log_decision(self.episode_id, name, args, _summarise(result))
        return result

    # -- handlers ----------------------------------------------------------

    def _search(self, args: dict) -> dict:
        result = self.acervo.search(**args)
        self.unavailable_streak = 0
        return result

    def _discover(self, args: dict) -> dict:
        query = str(args["q"])
        result = self.acervo.discover(query, int(args.get("limit", 10)))
        for candidate in result.get("candidates", []):
            self.state.allow(int(candidate["id"]), query)
            self.state.note_book(int(candidate["id"]),
                                 candidate.get("title", ""), query)
        return result

    def _parse_book(self, args: dict) -> dict:
        book_id = int(args["book_id"])
        if not self.state.is_allowed(book_id):
            return {"error": _not_discovered(book_id)}
        result = self.acervo.parse_book(book_id)
        self.state.note_book(book_id, result.get("title", ""), "",
                             result.get("coverage"))
        return result

    def _ingest(self, args: dict) -> dict:
        book_id = int(args["book_id"])
        if not self.state.is_allowed(book_id):
            return {"error": _not_discovered(book_id)}
        result = self.acervo.ingest(book_id, bool(args.get("reingest", False)))
        self.state.mark_ingested(book_id)
        if result.get("job_id"):
            self.state.set_pending_job(self.episode_id, str(result["job_id"]))
        return result

    def _reindex(self, args: dict) -> dict:
        book_id = int(args["book_id"])
        if not self.state.agent_ingested(book_id):
            return {"error": f"you did not ingest book {book_id}, so you "
                             f"cannot reindex it."}
        result = self.acervo.reindex(book_id)
        if result.get("job_id"):
            self.state.set_pending_job(self.episode_id, str(result["job_id"]))
        return result

    def _delete_book(self, args: dict) -> dict:
        book_id = int(args["book_id"])
        if not self.state.agent_ingested(book_id):
            return {"error": f"you did not ingest book {book_id}, so you "
                             f"cannot remove it."}
        detail = self.acervo.get_book(book_id)
        dense = str(detail.get("dense", ""))
        coverage = detail.get("coverage")
        dead = dense in ("DEAD", "corrupt") or (dense not in ("", "ok")
                                                and not dense.startswith("0/"))
        thin = coverage is not None and float(coverage) < MIN_COVERAGE
        if not (dead or thin):
            return {"error": f"book {book_id} is healthy (dense={dense!r}, "
                             f"coverage={coverage}). Only remove a book with a "
                             f"dead dense index or coverage below "
                             f"{MIN_COVERAGE}."}
        result = self.acervo.delete_book(book_id)
        self.state.mark_removed(book_id)
        return result

    def _record(self, args: dict) -> dict:
        verdict = str(args["verdict"])
        if verdict not in _VERDICTS:
            return {"error": f"verdict must be one of {', '.join(_VERDICTS)}"}
        text = str(args["question"])
        question_id = self._question_id(text, str(args["language"]),
                                        str(args.get("kind", "")))
        self.state.record_probe(question_id, args.get("top1_book"),
                                args.get("top1_path"), verdict,
                                str(args.get("note", "")))
        return {"question_id": question_id, "verdict": verdict}

    def _question_id(self, text: str, language: str, kind: str) -> int:
        existing = self.state.find_question(text)
        if existing is not None:
            return existing
        return self.state.add_question(text, language, kind)

    def _end_episode(self, args: dict) -> dict:
        self.finished = True
        self.closing_note = str(args.get("note", ""))
        return {"ok": True}


def _not_discovered(book_id: int) -> str:
    return (f"book {book_id} did not come from a discover call in this "
            f"session. Call discover first and use an id it returned.")


def _summarise(result: dict, limit: int = 160) -> str:
    """One line per decision — the audit trail stays readable after two days."""
    if "error" in result:
        return f"error: {result['error']}"[:limit]
    for key in ("passages", "candidates", "books"):
        if key in result:
            return f"{len(result[key])} {key}"
    text = json.dumps(result, ensure_ascii=False)
    return text[:limit]
```

- [ ] **Step 4: Run the tests to verify they pass**

Run: `PYTHONPATH="C:/dev/research/.claude/worktrees/teste-geral/src" C:/dev/research/.venv/Scripts/python.exe -m pytest tests/test_agent_toolbox.py -q`
Expected: 18 passed.

- [ ] **Step 5: Commit**

```bash
git add tools/agent/toolbox.py tests/test_agent_toolbox.py
git commit -m "feat: guard the agent's writes in code rather than in the prompt"
```

---

### Task 5: `llm.py` — the LM Studio client

**Files:**
- Create: `tools/agent/llm.py`
- Create: `tests/fixtures/lmstudio_tool_call.json`
- Test: `tests/test_agent_llm.py`
- Modify: `requirements.txt`

**Interfaces:**
- Consumes: nothing from earlier tasks.
- Produces:
  - `@dataclass(frozen=True) class ToolCall` with `id: str`, `name: str`, `args: dict`, `broken: bool = False`
  - `class LLMUnreachable(Exception)` — LM Studio is down or timed out. The daemon backs off on this and on nothing else.
  - `parse_tool_calls(message: dict) -> list[ToolCall]` — tolerates malformed JSON by returning the call with `args = {}` and `broken=True`
  - `class LMStudio` with `__init__(self, base_url="http://localhost:1234/v1", model="qwen3.8-9b-distill", timeout=600)` and `chat(self, messages: list[dict], tools: list[dict]) -> dict` returning the assistant message as a plain dict

- [ ] **Step 1: Record the fixture**

Create `tests/fixtures/lmstudio_tool_call.json` with the assistant message LM Studio actually returned when probed on 2026-09-01:

```json
{
  "role": "assistant",
  "content": "",
  "reasoning_content": "The user wants me to search for passages about \"stoic acceptance of fate\" using the search_acervo tool.",
  "tool_calls": [
    {
      "type": "function",
      "id": "m7EoE08mdSIR643g2HL46IbCHG9E2yeS",
      "function": {
        "name": "search_acervo",
        "arguments": "{\"q\":\"stoic acceptance of fate\",\"top\":10}"
      }
    }
  ]
}
```

- [ ] **Step 2: Write the failing test**

Create `tests/test_agent_llm.py`:

```python
"""Tool-call parsing, against a response LM Studio really produced.

Nothing here reaches the network: `LMStudio.chat` is exercised through an
injected fake client, and the parsing tests read the recorded fixture.
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from agent.llm import LLMUnreachable, LMStudio, ToolCall, parse_tool_calls

FIXTURE = Path(__file__).parent / "fixtures" / "lmstudio_tool_call.json"


def test_parses_the_recorded_lmstudio_response():
    message = json.loads(FIXTURE.read_text(encoding="utf-8"))

    calls = parse_tool_calls(message)

    assert calls == [ToolCall(id="m7EoE08mdSIR643g2HL46IbCHG9E2yeS",
                              name="search_acervo",
                              args={"q": "stoic acceptance of fate", "top": 10},
                              broken=False)]


def test_a_message_without_tool_calls_parses_to_nothing():
    assert parse_tool_calls({"role": "assistant", "content": "done"}) == []


def test_malformed_arguments_come_back_flagged_rather_than_raising():
    message = {"tool_calls": [{"id": "x", "type": "function", "function": {
        "name": "search", "arguments": "{\"q\": "}}]}

    call = parse_tool_calls(message)[0]

    assert call.broken is True
    assert call.args == {}
    assert call.name == "search"


def test_empty_arguments_parse_to_an_empty_dict_and_are_not_broken():
    message = {"tool_calls": [{"id": "x", "type": "function", "function": {
        "name": "list_books", "arguments": ""}}]}

    call = parse_tool_calls(message)[0]

    assert call.broken is False
    assert call.args == {}


def test_a_connection_failure_becomes_LLMUnreachable():
    """The daemon backs off on this and on nothing else, so the translation
    has to happen here rather than by catching `Exception` in the loop."""
    import openai

    class FailingCompletions:
        def create(self, **kwargs):
            raise openai.APIConnectionError(request=None)

    class FailingClient:
        chat = type("C", (), {"completions": FailingCompletions()})()

    llm = LMStudio()
    llm.client = FailingClient()

    with pytest.raises(LLMUnreachable):
        llm.chat([{"role": "user", "content": "go"}], tools=[])


def test_chat_sends_the_model_and_tools_and_returns_a_plain_dict():
    captured = {}

    class FakeCompletions:
        def create(self, **kwargs):
            captured.update(kwargs)

            class Choice:
                message = type("M", (), {
                    "model_dump": staticmethod(
                        lambda: {"role": "assistant", "content": "hi"})})()

            return type("R", (), {"choices": [Choice()]})()

    class FakeClient:
        chat = type("C", (), {"completions": FakeCompletions()})()

    llm = LMStudio(model="qwen3.8-9b-distill")
    llm.client = FakeClient()

    message = llm.chat([{"role": "user", "content": "go"}], tools=[{"a": 1}])

    assert message == {"role": "assistant", "content": "hi"}
    assert captured["model"] == "qwen3.8-9b-distill"
    assert captured["tools"] == [{"a": 1}]
    assert captured["messages"][0]["content"] == "go"
```

- [ ] **Step 3: Run it to make sure it fails**

Run: `PYTHONPATH="C:/dev/research/.claude/worktrees/teste-geral/src" C:/dev/research/.venv/Scripts/python.exe -m pytest tests/test_agent_llm.py -q`
Expected: FAIL — `ModuleNotFoundError: No module named 'agent.llm'`.

- [ ] **Step 4: Add the dependency**

Append to `requirements.txt`:

```
openai>=1.40
```

Install it: `C:/dev/research/.venv/Scripts/python.exe -m pip install "openai>=1.40"`

- [ ] **Step 5: Write the client**

Create `tools/agent/llm.py`:

```python
"""The local model, reached through LM Studio's OpenAI-compatible endpoint.

`openai` is a client library here, not a provider choice — the model is
`qwen3.8-9b-distill` running on this machine, and no request leaves it.
"""
from __future__ import annotations

import json
from dataclasses import dataclass

from openai import APIConnectionError, APITimeoutError, OpenAI


class LLMUnreachable(Exception):
    """LM Studio is down, or the model took longer than the timeout.

    Translated here rather than caught as a bare `Exception` in the daemon:
    the loop backs off on this and on nothing else, so a bug in the episode
    code must not look like a network blip.
    """


@dataclass(frozen=True)
class ToolCall:
    id: str
    name: str
    args: dict
    broken: bool = False


def parse_tool_calls(message: dict) -> list[ToolCall]:
    """Read the assistant message's tool calls.

    Malformed JSON arrives flagged rather than raised: a 9B model producing
    half a JSON object is an ordinary event, and the loop answers it with a
    tool error the model can correct — not with a traceback.
    """
    calls: list[ToolCall] = []
    for raw in message.get("tool_calls") or []:
        function = raw.get("function", {})
        arguments = function.get("arguments", "") or ""
        if not arguments.strip():
            calls.append(ToolCall(raw.get("id", ""), function.get("name", ""), {}))
            continue
        try:
            parsed = json.loads(arguments)
        except json.JSONDecodeError:
            calls.append(ToolCall(raw.get("id", ""), function.get("name", ""),
                                  {}, broken=True))
            continue
        if not isinstance(parsed, dict):
            calls.append(ToolCall(raw.get("id", ""), function.get("name", ""),
                                  {}, broken=True))
            continue
        calls.append(ToolCall(raw.get("id", ""), function.get("name", ""), parsed))
    return calls


class LMStudio:
    def __init__(self, base_url: str = "http://localhost:1234/v1",
                 model: str = "qwen3.8-9b-distill",
                 timeout: int = 600) -> None:
        self.model = model
        # LM Studio ignores the key but the SDK requires one to be present.
        self.client = OpenAI(base_url=base_url, api_key="lm-studio",
                             timeout=timeout, max_retries=0)

    def chat(self, messages: list[dict], tools: list[dict]) -> dict:
        try:
            response = self.client.chat.completions.create(
                model=self.model, messages=messages, tools=tools)
        except (APIConnectionError, APITimeoutError) as error:
            raise LLMUnreachable(str(error) or "LM Studio did not answer") from error
        return response.choices[0].message.model_dump()
```

- [ ] **Step 6: Run the tests to verify they pass**

Run: `PYTHONPATH="C:/dev/research/.claude/worktrees/teste-geral/src" C:/dev/research/.venv/Scripts/python.exe -m pytest tests/test_agent_llm.py -q`
Expected: 6 passed.

- [ ] **Step 7: Confirm `openai` did not leak into `src/`**

Run: `PYTHONPATH="C:/dev/research/.claude/worktrees/teste-geral/src" C:/dev/research/.venv/Scripts/python.exe -m pytest tests/test_dependency_rule.py tests/test_stores.py -q`
Expected: all pass.

- [ ] **Step 8: Commit**

```bash
git add tools/agent/llm.py tests/test_agent_llm.py tests/fixtures/lmstudio_tool_call.json requirements.txt
git commit -m "feat: talk to the local model through LM Studio"
```

---

### Task 6: `episode.py` — the digest and one episode

**Files:**
- Create: `tools/agent/episode.py`
- Test: `tests/test_agent_episode.py`

**Interfaces:**
- Consumes: `agent.state.State`, `agent.toolbox.Toolbox`, `agent.toolbox.TOOLS`, `agent.llm.parse_tool_calls`, `agent.llm.ToolCall`.
- Produces:
  - `SYSTEM_PROMPT: str`
  - `build_digest(state: State) -> str`
  - `run_episode(llm, toolbox: Toolbox, state: State, max_calls: int = 40) -> str` returning the closing note. `llm` need only expose `chat(messages, tools) -> dict`.
  - `MAX_BROKEN = 3`, `MAX_UNAVAILABLE = 3`

- [ ] **Step 1: Write the failing test**

Create `tests/test_agent_episode.py`:

```python
"""One episode, driven by a scripted LLM. No network, no LM Studio."""
from __future__ import annotations

import json

import pytest

from agent.episode import build_digest, run_episode
from agent.state import State
from agent.toolbox import Toolbox


class ScriptedLLM:
    """Replays a list of assistant messages, one per chat() call."""

    def __init__(self, script):
        self.script = list(script)
        self.seen = []

    def chat(self, messages, tools):
        # Copy: `run_episode` mutates one list in place, so storing the
        # reference would make every recorded turn look identical.
        self.seen.append(list(messages))
        return self.script.pop(0) if self.script else {
            "role": "assistant", "content": "nothing left"}


def tool_call(name, args, call_id="c1"):
    return {"role": "assistant", "content": "", "tool_calls": [
        {"id": call_id, "type": "function", "function": {
            "name": name, "arguments": json.dumps(args)}}]}


class FakeAcervo:
    def __init__(self, **canned):
        self.canned = canned

    def __getattr__(self, name):
        return lambda *a, **k: self.canned.get(name, {})


@pytest.fixture()
def state(tmp_path):
    return State(tmp_path / "state.db")


def test_the_digest_reports_counts_open_questions_and_the_last_note(state):
    state.add_question("What is amor fati?", "en", "concept")
    episode = state.start_episode()
    state.close_episode(episode, cycles=2, closing_note="ingest Seneca next")

    digest = build_digest(state)

    assert "What is amor fati?" in digest
    assert "ingest Seneca next" in digest
    assert "en" in digest


def test_the_digest_of_an_empty_state_says_the_acervo_is_empty(state):
    digest = build_digest(state)

    assert "0" in digest
    assert "empty" in digest.lower()


def test_an_episode_runs_tools_until_the_model_ends_it(state):
    llm = ScriptedLLM([
        tool_call("search", {"q": "amor fati"}),
        tool_call("record", {"question": "amor fati", "language": "en",
                             "kind": "concept", "verdict": "empty"}),
        tool_call("end_episode", {"note": "nothing ingested yet"}),
    ])
    toolbox = Toolbox(FakeAcervo(search={"passages": []}), state,
                      state.start_episode())

    note = run_episode(llm, toolbox, state)

    assert note == "nothing ingested yet"
    assert state.decision_counts()["search"] == 1
    assert state.counts()["questions"] == 1


def test_an_episode_stops_at_the_call_ceiling(state):
    llm = ScriptedLLM([tool_call("list_books", {}) for _ in range(20)])
    toolbox = Toolbox(FakeAcervo(list_books={"books": []}), state,
                      state.start_episode())

    run_episode(llm, toolbox, state, max_calls=3)

    assert state.decision_counts()["list_books"] == 3


def test_a_reply_with_no_tool_call_is_nudged_once_then_ends_the_episode(state):
    llm = ScriptedLLM([{"role": "assistant", "content": "I think I am done."},
                       {"role": "assistant", "content": "Still done."}])
    toolbox = Toolbox(FakeAcervo(), state, state.start_episode())

    note = run_episode(llm, toolbox, state, max_calls=10)

    assert "Still done." in note or "done" in note.lower()
    assert len(llm.seen) == 2


def test_three_malformed_tool_calls_in_a_row_close_the_episode(state):
    broken = {"role": "assistant", "content": "", "tool_calls": [
        {"id": "c", "type": "function",
         "function": {"name": "search", "arguments": "{\"q\": "}}]}
    llm = ScriptedLLM([broken] * 10)
    toolbox = Toolbox(FakeAcervo(), state, state.start_episode())

    run_episode(llm, toolbox, state, max_calls=20)

    assert len(llm.seen) == 3


def test_tool_results_are_fed_back_with_the_matching_call_id(state):
    llm = ScriptedLLM([tool_call("list_books", {}, call_id="abc"),
                       tool_call("end_episode", {"note": "done"})])
    toolbox = Toolbox(FakeAcervo(list_books={"books": []}), state,
                      state.start_episode())

    run_episode(llm, toolbox, state)

    second_turn = llm.seen[1]
    results = [m for m in second_turn if m.get("role") == "tool"]
    assert results and results[0]["tool_call_id"] == "abc"
```

- [ ] **Step 2: Run it to make sure it fails**

Run: `PYTHONPATH="C:/dev/research/.claude/worktrees/teste-geral/src" C:/dev/research/.venv/Scripts/python.exe -m pytest tests/test_agent_episode.py -q`
Expected: FAIL — `ModuleNotFoundError: No module named 'agent.episode'`.

- [ ] **Step 3: Write the episode**

Create `tools/agent/episode.py`:

```python
"""One episode: a fresh conversation, seeded by a fixed-size digest.

The digest is what makes a long run possible on a small model. Context never
grows across episodes — each one starts from the same-sized summary of durable
state, so the loop can run for days without a compaction strategy.
"""
from __future__ import annotations

import json

from .llm import parse_tool_calls
from .state import State
from .toolbox import TOOLS, Toolbox

MAX_BROKEN = 3
MAX_UNAVAILABLE = 3

SYSTEM_PROMPT = """\
You curate a semantic library of public-domain books. Its niche is philosophy \
and personal development, in several languages.

You work alone, through tools. Your job, every episode:

1. Write questions a reader of this niche would actually ask. Ask in whichever \
language suits the material; the library is multilingual and you should not \
let one language dominate.
2. Search the library for each question.
3. Judge the answer and call `record` with your verdict: `answered` if a \
returned passage really answers it, `weak` if the passages are related but do \
not answer, `empty` if nothing came back.
4. Where the library falls short, `discover` books on Project Gutenberg, \
`parse_book` a candidate to see its text coverage, and `ingest` the ones worth \
having. Ingestion returns a job — poll it with `job_status` until it finishes.
5. After an ingestion finishes, search the same question AGAIN and record the \
new verdict. An ingestion you did not verify did not close anything.
6. Remove what came in bad: `delete_book` works only on books you ingested \
that have low coverage or a dead dense index.

Rules the tools enforce, so do not fight them: you cannot ingest a book id \
that did not come from your own `discover` call, and you cannot remove a book \
you did not ingest or one that is healthy.

An empty search result means the library lacks the material. A tool error \
saying the acervo is unavailable means the store is broken — it says nothing \
about coverage, so do not record a verdict from it.

When you have done a useful stretch of work, call `end_episode` with a note to \
your future self: what you did, and what to pick up next. You will read that \
note at the start of the next episode.
"""


def build_digest(state: State) -> str:
    counts = state.counts()
    languages = state.language_coverage()
    lines = [
        "## Library state",
        f"books ingested: {counts['books_ingested']}   "
        f"removed: {counts['books_removed']}",
        f"curriculum: {counts['questions']} questions, "
        f"{counts['answered']} answered, {counts['open']} open",
    ]
    if counts["books_ingested"] == 0:
        lines.append("The library is empty. Nothing has been ingested yet.")
    lines.append("questions by language: " + (
        ", ".join(f"{code}={n}" for code, n in languages.items()) or "none yet"))

    opened = state.open_questions(limit=10)
    lines.append("")
    lines.append("## Open questions (oldest first)")
    if opened:
        lines.extend(
            f"- [{question.language}] {question.text} "
            f"(last verdict: {question.last_verdict or 'never probed'})"
            for question in opened)
    else:
        lines.append("- none")

    recent = state.recent_decisions(limit=10)
    lines.append("")
    lines.append("## Your last decisions (newest first)")
    if recent:
        lines.extend(f"- {line}" for line in recent)
    else:
        lines.append("- none")

    note = state.last_closing_note()
    lines.append("")
    lines.append("## Note you left at the end of your last episode")
    lines.append(note or "- none, this is your first episode")
    return "\n".join(lines)


def run_episode(llm, toolbox: Toolbox, state: State,
                max_calls: int = 40) -> str:
    """Drive one conversation to its end and return the closing note.

    `llm` only has to expose `chat(messages, tools) -> dict`, which is what
    lets the tests script it without touching LM Studio.
    """
    messages: list[dict] = [
        {"role": "system", "content": SYSTEM_PROMPT},
        {"role": "user", "content": build_digest(state) +
                                    "\n\nContinue the work. Use your tools."},
    ]
    calls_made = 0
    broken_streak = 0
    nudged = False

    while calls_made < max_calls and not toolbox.finished:
        message = llm.chat(messages, TOOLS)
        messages.append(_assistant_turn(message))
        tool_calls = parse_tool_calls(message)

        if not tool_calls:
            if nudged:
                return message.get("content", "") or "ended without a note"
            nudged = True
            messages.append({
                "role": "user",
                "content": "Answer with a tool call, or call end_episode with "
                           "a note if you are finished."})
            continue
        nudged = False

        for call in tool_calls:
            if call.broken:
                broken_streak += 1
                messages.append(_tool_result(
                    call.id, {"error": "your arguments were not valid JSON. "
                                       "Send one JSON object."}))
                continue
            broken_streak = 0
            result = toolbox.call(call.name, call.args)
            calls_made += 1
            messages.append(_tool_result(call.id, result))
            if toolbox.finished:
                break

        if broken_streak >= MAX_BROKEN:
            return "episode closed: three malformed tool calls in a row"
        if toolbox.unavailable_streak >= MAX_UNAVAILABLE:
            return "episode closed: the acervo was unavailable three times"

    return toolbox.closing_note or "episode closed at the call ceiling"


def _assistant_turn(message: dict) -> dict:
    """Echo back only what the API needs — `reasoning_content` is LM Studio's
    own field and re-sending it wastes the small context this model has."""
    turn: dict = {"role": "assistant", "content": message.get("content", "") or ""}
    if message.get("tool_calls"):
        turn["tool_calls"] = message["tool_calls"]
    return turn


def _tool_result(call_id: str, result: dict) -> dict:
    return {"role": "tool", "tool_call_id": call_id,
            "content": json.dumps(result, ensure_ascii=False)[:4000]}
```

- [ ] **Step 4: Run the tests to verify they pass**

Run: `PYTHONPATH="C:/dev/research/.claude/worktrees/teste-geral/src" C:/dev/research/.venv/Scripts/python.exe -m pytest tests/test_agent_episode.py -q`
Expected: 7 passed.

- [ ] **Step 5: Commit**

```bash
git add tools/agent/episode.py tests/test_agent_episode.py
git commit -m "feat: run one episode from a fixed-size digest of durable state"
```

---

### Task 7: `__main__.py` — the daemon, the stop signal and the report

**Files:**
- Create: `tools/agent/__main__.py`
- Test: `tests/test_agent_daemon.py`

**Interfaces:**
- Consumes: everything from Tasks 2, 3, 4, 5, 6.
- Produces:
  - `should_stop(stop_file: Path) -> bool`
  - `run_forever(llm, acervo, state, stop_file, sleep=..., between_episodes=None, max_calls=40, pause=2.0, backoff_start=5.0, backoff_max=300.0) -> int` returning the number of episodes run; it exits when `should_stop` is true or `SIGINT` was received, and backs off exponentially on `LLMUnreachable`
  - `render_report(state: State) -> str`
  - `main(argv: list[str] | None = None) -> int`

- [ ] **Step 1: Write the failing test**

Create `tests/test_agent_daemon.py`:

```python
"""The loop's own behaviour: it stops when told, and it reports."""
from __future__ import annotations

import json

from agent.__main__ import render_report, run_forever, should_stop
from agent.llm import LLMUnreachable
from agent.state import State


class FakeAcervo:
    def __getattr__(self, name):
        return lambda *a, **k: {}


def end_episode_message(note):
    return {"role": "assistant", "content": "", "tool_calls": [
        {"id": "c", "type": "function", "function": {
            "name": "end_episode", "arguments": json.dumps({"note": note})}}]}


class EndingLLM:
    """Ends every episode immediately, counting how many it was asked for."""

    def __init__(self):
        self.episodes = 0

    def chat(self, messages, tools):
        self.episodes += 1
        return end_episode_message(f"episode {self.episodes}")


def test_the_stop_file_stops_the_loop(tmp_path):
    stop = tmp_path / "STOP"
    assert should_stop(stop) is False

    stop.write_text("", encoding="utf-8")
    assert should_stop(stop) is True


def test_the_loop_stops_as_soon_as_the_stop_file_appears(tmp_path):
    state = State(tmp_path / "state.db")
    stop = tmp_path / "STOP"
    llm = EndingLLM()

    def after_each():
        stop.write_text("", encoding="utf-8")

    episodes = run_forever(llm, FakeAcervo(), state, stop, sleep=lambda _: None,
                           between_episodes=after_each)

    assert episodes == 1
    assert llm.episodes == 1


def test_each_episode_closes_with_its_note_so_the_next_one_reads_it(tmp_path):
    state = State(tmp_path / "state.db")
    stop = tmp_path / "STOP"
    calls = {"n": 0}

    def after_each():
        calls["n"] += 1
        if calls["n"] == 2:
            stop.write_text("", encoding="utf-8")

    run_forever(EndingLLM(), FakeAcervo(), state, stop, sleep=lambda _: None,
                between_episodes=after_each)

    assert state.last_closing_note() == "episode 2"


def test_lm_studio_being_down_backs_off_instead_of_burning_episodes(tmp_path):
    """Prevents: a dead LM Studio turning into thousands of empty episodes."""
    state = State(tmp_path / "state.db")
    stop = tmp_path / "STOP"
    slept = []
    attempts = {"n": 0}

    class FlakyLLM:
        def chat(self, messages, tools):
            attempts["n"] += 1
            if attempts["n"] <= 3:
                raise LLMUnreachable("connection refused")
            stop.write_text("", encoding="utf-8")
            return end_episode_message("recovered")

    episodes = run_forever(FlakyLLM(), FakeAcervo(), state, stop,
                           sleep=slept.append, backoff_start=5.0)

    assert slept[:3] == [5.0, 10.0, 20.0]
    assert episodes == 1
    assert state.last_closing_note() == "recovered"


def test_a_failed_episode_is_not_counted_and_leaves_no_closing_note(tmp_path):
    state = State(tmp_path / "state.db")
    stop = tmp_path / "STOP"
    attempts = {"n": 0}

    class FailingOnceLLM:
        def chat(self, messages, tools):
            attempts["n"] += 1
            if attempts["n"] == 1:
                raise LLMUnreachable("down")
            stop.write_text("", encoding="utf-8")
            return end_episode_message("first real episode")

    run_forever(FailingOnceLLM(), FakeAcervo(), state, stop,
                sleep=lambda _: None)

    assert state.last_closing_note() == "first real episode"


def test_the_report_names_what_was_ingested_and_the_curriculum(tmp_path):
    state = State(tmp_path / "state.db")
    question = state.add_question("What is amor fati?", "en", "concept")
    state.record_probe(question, 2680, "ch1/p1", "answered", "")
    state.add_question("O que e' ataraxia?", "pt", "concept")
    state.allow(2680, "stoicism")
    state.note_book(2680, "Meditations", "stoicism", 0.97)
    state.mark_ingested(2680)
    episode = state.start_episode()
    state.log_decision(episode, "search", {"q": "x"}, "0 passages")

    report = render_report(state)

    assert "2680" in report and "Meditations" in report
    assert "1/2" in report or "50" in report
    assert "en" in report and "pt" in report
    assert "search" in report
```

- [ ] **Step 2: Run it to make sure it fails**

Run: `PYTHONPATH="C:/dev/research/.claude/worktrees/teste-geral/src" C:/dev/research/.venv/Scripts/python.exe -m pytest tests/test_agent_daemon.py -q`
Expected: FAIL — `ModuleNotFoundError: No module named 'agent.__main__'`.

- [ ] **Step 3: Write the daemon**

Create `tools/agent/__main__.py`:

```python
"""The loop. Runs until the user stops it — Ctrl+C, or a STOP file.

Stopping never kills an ingestion in flight: the current tool call finishes,
the episode is closed with a note, and the id of any running job is written to
state so the next run picks the polling back up.
"""
from __future__ import annotations

import argparse
import signal
import sys
import time
from pathlib import Path
from typing import Callable

from .acervo import Acervo
from .episode import run_episode
from .llm import LLMUnreachable, LMStudio
from .state import State
from .toolbox import Toolbox

DEFAULT_STATE = Path("dados/agent/state.db")
DEFAULT_STOP = Path("dados/agent/STOP")

_interrupted = False


def _on_signal(signum, frame) -> None:  # pragma: no cover - signal path
    global _interrupted
    _interrupted = True
    print("\nstop requested — finishing the current episode", file=sys.stderr)


def should_stop(stop_file: Path) -> bool:
    return _interrupted or Path(stop_file).exists()


def run_forever(llm, acervo, state: State, stop_file: Path,
                sleep: Callable[[float], None] = time.sleep,
                between_episodes: Callable[[], None] | None = None,
                max_calls: int = 40, pause: float = 2.0,
                backoff_start: float = 5.0, backoff_max: float = 300.0) -> int:
    """Run episodes back to back until told to stop. Returns episodes run.

    A dead LM Studio backs off exponentially instead of spinning: without it,
    an unreachable model turns into thousands of empty episode rows in
    minutes. The backoff resets as soon as one episode completes.
    """
    episodes = 0
    backoff = backoff_start
    while not should_stop(stop_file):
        episode_id = state.start_episode()
        toolbox = Toolbox(acervo=acervo, state=state, episode_id=episode_id)
        try:
            note = run_episode(llm, toolbox, state, max_calls=max_calls)
        except LLMUnreachable as error:
            print(f"LM Studio unreachable ({error}); retrying in {backoff:.0f}s",
                  file=sys.stderr)
            sleep(backoff)
            backoff = min(backoff * 2, backoff_max)
            continue
        backoff = backoff_start
        state.close_episode(episode_id, cycles=max_calls, closing_note=note)
        episodes += 1
        if between_episodes is not None:
            between_episodes()
        if should_stop(stop_file):
            break
        sleep(pause)
    return episodes


def render_report(state: State) -> str:
    counts = state.counts()
    answered, total = counts["answered"], counts["questions"]
    rate = f"{answered}/{total}" if total else "0/0"
    percent = f"{(100 * answered / total):.0f}%" if total else "n/a"
    lines = [
        "# Agent report",
        "",
        f"curriculum answered: {rate} ({percent})",
        f"books ingested: {counts['books_ingested']}   "
        f"removed: {counts['books_removed']}",
        "",
        "## Questions by language",
    ]
    coverage = state.language_coverage()
    if coverage:
        lines.extend(f"- {code}: {n}" for code, n in coverage.items())
    else:
        lines.append("- none")
    lines += ["", "## Books"]
    books = [book for book in state.books() if book["ingested_at"]]
    if books:
        for book in books:
            status = "removed" if book["removed_at"] else "ingested"
            coverage_text = ("" if book["parsed_coverage"] is None
                             else f", coverage {book['parsed_coverage']:.2f}")
            lines.append(f"- {book['id']} {book['title']} — {status}"
                         f"{coverage_text} (found via {book['discovered_by']!r})")
    else:
        lines.append("- none")
    lines += ["", "## Decisions by tool"]
    decisions = state.decision_counts()
    if decisions:
        lines.extend(f"- {tool}: {n}" for tool, n in decisions.items())
    else:
        lines.append("- none")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m tools.agent",
        description="An LLM that curates the acervo on its own.")
    parser.add_argument("command", nargs="?", default="run",
                        choices=["run", "report"])
    parser.add_argument("--api", default="http://127.0.0.1:8001")
    parser.add_argument("--lm", default="http://localhost:1234/v1")
    parser.add_argument("--model", default="qwen3.8-9b-distill")
    parser.add_argument("--state", type=Path, default=DEFAULT_STATE)
    parser.add_argument("--stop-file", type=Path, default=DEFAULT_STOP)
    parser.add_argument("--max-calls", type=int, default=40)
    args = parser.parse_args(argv)

    state = State(args.state)
    if args.command == "report":
        print(render_report(state))
        return 0

    if Path(args.stop_file).exists():
        Path(args.stop_file).unlink()
    signal.signal(signal.SIGINT, _on_signal)

    pending = state.pending_job()
    if pending:
        print(f"a job from the last run may still be going: {pending}",
              file=sys.stderr)

    episodes = run_forever(
        llm=LMStudio(base_url=args.lm, model=args.model),
        acervo=Acervo(base=args.api), state=state,
        stop_file=args.stop_file, max_calls=args.max_calls)
    print(f"\nstopped after {episodes} episodes", file=sys.stderr)
    print(render_report(state))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
```

- [ ] **Step 4: Run the tests to verify they pass**

Run: `PYTHONPATH="C:/dev/research/.claude/worktrees/teste-geral/src" C:/dev/research/.venv/Scripts/python.exe -m pytest tests/test_agent_daemon.py -q`
Expected: 6 passed.

An episode that dies on `LLMUnreachable` leaves an `episode` row with no `ended_at`. That is deliberate: it records that downtime happened, and the backoff cap bounds how many such rows a long outage can create (at `backoff_max=300`, a dozen an hour). `last_closing_note()` ignores them, so a failed episode never seeds the next one's digest.

- [ ] **Step 5: Run the whole suite — nothing else may have broken**

Run: `PYTHONPATH="C:/dev/research/.claude/worktrees/teste-geral/src" C:/dev/research/.venv/Scripts/python.exe -m pytest -q`
Expected: every agent test passes, and the **only** failures are in `tests/test_api_live.py` and `tests/test_dense_integrity_live.py` (7 of them, measured at Task 2). Those two files need an acervo with ingested books and non-zero vectors; this worktree's acervo is empty by design, so they cannot pass here and their failure is not a regression. A failure anywhere else is.

- [ ] **Step 6: Commit**

```bash
git add tools/agent/__main__.py tests/test_agent_daemon.py
git commit -m "feat: run the agent until the user stops it, then report"
```

---

### Task 8: The live episode, and the docs

The opt-in integration test, plus the two documentation edits the spec calls for.

**Files:**
- Create: `tests/test_agent_live.py`
- Modify: `CLAUDE.md`
- Modify: `docs/COMANDOS.md`

**Interfaces:**
- Consumes: everything above.
- Produces: nothing later tasks depend on.

- [ ] **Step 1: Write the opt-in integration test**

Create `tests/test_agent_live.py`:

```python
"""One episode against the live test API on 8001, with a scripted LLM.

Marked `live` and skipped unless the API answers, in the same spirit as the
repo's other live tests: the value is proving the tool layer speaks to the
real server, not re-testing the server.
"""
from __future__ import annotations

import json

import pytest

from agent.acervo import Acervo, AcervoError
from agent.episode import run_episode
from agent.state import State
from agent.toolbox import Toolbox

API = "http://127.0.0.1:8001"


def api_is_up() -> bool:
    try:
        Acervo(base=API, timeout=3).list_books()
        return True
    except AcervoError:
        return False


pytestmark = pytest.mark.skipif(
    not api_is_up(), reason=f"no acervo-api on {API}")


def call(name, args, call_id="c1"):
    return {"role": "assistant", "content": "", "tool_calls": [
        {"id": call_id, "type": "function",
         "function": {"name": name, "arguments": json.dumps(args)}}]}


class ScriptedLLM:
    def __init__(self, script):
        self.script = list(script)

    def chat(self, messages, tools):
        return self.script.pop(0)


def test_a_scripted_episode_reaches_the_real_api(tmp_path):
    state = State(tmp_path / "state.db")
    toolbox = Toolbox(Acervo(base=API), state, state.start_episode())
    llm = ScriptedLLM([
        call("search", {"q": "amor fati", "top": 3}),
        call("record", {"question": "amor fati", "language": "en",
                        "kind": "concept", "verdict": "empty",
                        "note": "acervo may be empty"}),
        call("discover", {"q": "stoicism", "limit": 3}),
        call("end_episode", {"note": "live smoke"}),
    ])

    note = run_episode(llm, toolbox, state)

    assert note == "live smoke"
    assert state.decision_counts()["discover"] == 1
    assert state.counts()["questions"] == 1


def test_ingest_of_a_book_discover_never_returned_is_refused_against_the_real_api(
        tmp_path):
    """The invariant, proven against the live server: nothing was written."""
    state = State(tmp_path / "state.db")
    acervo = Acervo(base=API)
    toolbox = Toolbox(acervo, state, state.start_episode())
    before = acervo.list_books()["total"]

    result = toolbox.call("ingest", {"book_id": 99999999})

    assert "error" in result
    assert acervo.list_books()["total"] == before
```

- [ ] **Step 2: Run it against the live API**

Run: `PYTHONPATH="C:/dev/research/.claude/worktrees/teste-geral/src" C:/dev/research/.venv/Scripts/python.exe -m pytest tests/test_agent_live.py -q`
Expected: 2 passed (or 2 skipped if the API on 8001 is not running — start it as in Task 1, Step 6, and re-run; a skipped run is not a pass).

- [ ] **Step 3: Correct the "no LLM" claim in `CLAUDE.md`**

In the Overview section, replace:

```
**No LLM is involved anywhere**: neither ingestion nor search calls a
generative model.
```

with:

```
**No LLM is involved anywhere in the acervo itself**: neither ingestion nor
search calls a generative model. The one generative model in the repository
is a *consumer* of the API, not part of it — `tools/agent/` drives
`acervo-api` over HTTP with a local model served by LM Studio (see
`docs/superpowers/specs/2026-09-01-agente-autonomo-acervo-design.md`); it
imports nothing from `src/`.
```

- [ ] **Step 4: Document the commands**

Append to `docs/COMANDOS.md`:

```markdown
## O agente autônomo (`tools/agent/`)

Uma LLM local dirige a API sozinha: escreve o próprio currículo de perguntas,
descobre livros no Gutenberg, ingere, re-busca para verificar que a lacuna
fechou, e remove o que entrou ruim. Roda até você mandar parar.

```bash
python -m tools.agent                    # roda até Ctrl+C ou dados/agent/STOP
python -m tools.agent report             # o que ele fez até agora
python -m tools.agent --api http://127.0.0.1:8001 --model qwen3.8-9b-distill
```

Precisa do LM Studio servindo em `http://localhost:1234/v1` e do `acervo-api`
no ar. Parar (`Ctrl+C` ou criar `dados/agent/STOP`) termina a tool call em
andamento e fecha o episódio — **nunca** mata uma ingestão pela metade.

O estado vive em `dados/agent/state.db` (SQLite). Toda chamada de tool vira uma
linha na tabela `decision`: é por ali que se lê o que o agente decidiu, não
pelo log.
```

- [ ] **Step 5: Run the whole suite one last time**

Run: `PYTHONPATH="C:/dev/research/.claude/worktrees/teste-geral/src" C:/dev/research/.venv/Scripts/python.exe -m pytest -q`
Expected: as in Task 7 Step 5 — every agent test passes, and the only failures are the 7 in `tests/test_api_live.py` and `tests/test_dense_integrity_live.py`, which need an ingested corpus this worktree's acervo deliberately does not have.

- [ ] **Step 6: Commit**

```bash
git add tests/test_agent_live.py CLAUDE.md docs/COMANDOS.md
git commit -m "test: prove the agent's invariants against the live API"
```

---

## Verification

After Task 8, the following must all be true. Check each by running it, not by reading the code:

1. `PYTHONPATH=<worktree>/src <venv>/python -m pytest -q` → 0 failures, with the agent tests present.
2. `curl -s http://127.0.0.1:8000/books` → still the main checkout's 20 books.
3. `curl -s http://127.0.0.1:8001/books` → the test acervo, whatever the agent has put there.
4. `python -m tools.agent report` → prints a report without error on an empty state.
5. `grep -rn "openai" src/` → no matches.
